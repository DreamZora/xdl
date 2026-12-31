"""Check engine failures, replay boundaries and explicit retries on both front ends."""

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from itertools import islice
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from ..legacy_release import source as original
from ..orc.measure import encoded
from ..stage6a.oracle import _unique_object
from .cases import SUITES, vectors, workloads
from .check_session import check_trace, request
from .edits import finish, launch
from .engine_cases import ENGINES
from .long_session import encode
from .measure import compare, digest
from .widths import WORD, word_vectors

# Source tokens driving the first output, including resolved defaults.
DRIVES = {
    "counter": ("value", 8, 23, "count", {"W": 4}),
    "adder65": ("sum_out", 8, 21, "slice", {"W": 65}),
    "fifo2": ("ready_in", 21, 26, "ready", {"W": 8}),
    "pair": ("a", 9, 26, "data", {"W": 8}),
    "uart": ("ready_in", 31, 32, "ready_in", {"DIV": 8}),
    "rig": ("ta", 7, 22, "tx_x", {}),
    "pipe": ("ready_in", 8, 28, "ready_in", {}),
    "round_robin": ("ready_a", 19, 27, "ready_in", {"DIV": 3}),
    "alu32": ("y", 26, 23, "?", {}),
    "mac2": ("weight0", 14, 31, "weight", {}),
}
STIMULUS = "run.jsonl"
BOUNDARIES = (1024, 1025, 2049)
WIDTH = "LLVM ORC supports values up to 128 bits, got 129 bits"
EVENTS = "ORC does not support explicit clock events"
EDGE = "ORC requires combinational logic or one edge with synchronous reset"


def span(file, line, column, token):
    return dict(file=file, line=line, column=column, end_column=column+len(token))


def fingerprint(data):
    return sha256(data).hexdigest()


def lines(rows):
    return b"".join(map(encoded, rows))


def observations(rows, mode="sim"):
    if mode == "events":
        return [dict(event=i, after=r["expect"]) for i, r in enumerate(rows, 1)]
    return [dict(sample=i, before=r.get("before"), after=r["expect"])
            for i, r in enumerate(rows, 1)]


def complete(trace, engine, mode):
    key = "events" if mode == "events" else "samples"
    return lines(trace) + encoded(dict(engine=engine, status="ok", checked=len(trace),
                                       **{key: len(trace)}))


def check_failure(reply, cli, diagnostic, prefix, detail):
    """Same primary span, single error and exact delivered prefix on both paths."""
    if (set(reply) != {"version", "ok", "diagnostic", "trace"} or reply["ok"] is not False
            or cli.returncode != 1):
        raise ValueError("engine failure changed status or fields")
    check_trace(reply, prefix)
    compare(cli.stdout, prefix)
    got = reply["diagnostic"]
    message = got.get("message")
    if (not message or not message.startswith(detail) or "\n" in message
            or (diagnostic["code"] == "E_TARGET" and message != detail)
            or encode(got) != encode(diagnostic | dict(message=message))):
        raise ValueError(f"incorrect first diagnostic: {got}")
    at = diagnostic["primary"]
    expected = (f"{at['file']}:{at['line']}:{at['column']}: {diagnostic['code']}: "
                f"{message} (end column {at['end_column']})\n")
    compare(cli.stderr, expected.encode())


@dataclass
class Run:
    binary: Path
    session: subprocess.Popen
    work: Path
    files: list[str]
    params: dict

    def invoke(self, engine, mode, stimulus, *, cli=True):
        (self.work / STIMULUS).write_bytes(stimulus)
        top, *libs = self.files
        reply = request(self.session, dict(version=1, top=top, libs=libs, params=self.params,
                                           engine=engine, **{mode: STIMULUS}))
        if not cli:
            return reply, None
        args = [self.binary, top, "--engine", engine, f"--{mode}", STIMULUS, "--batch-size", "257"]
        for lib in libs:
            args += ["--lib", lib]
        for name, value in self.params.items():
            args += ["-P", f"{name}={value}"]
        return reply, subprocess.run(args, cwd=self.work, capture_output=True, timeout=30)

    def success(self, engine, mode, rows, trace, hit, *, cli=True):
        reply, result = self.invoke(engine, mode, lines(rows), cli=cli)
        want = complete(trace, engine, mode)
        if (reply["ok"] is not True or reply["plan_reused"] is not hit or "diagnostic" in reply
                or (hit and reply["rebuilt"] != [])):
            raise ValueError(f"{self.files[0]}: unexpected success or reuse: {reply.get('diagnostic')}")
        check_trace(reply, want)
        if cli:
            if result.returncode or result.stderr:
                raise ValueError(f"{result.args}: {result.stderr!r}")
            compare(result.stdout, want)
        return reply["trace"][-1]["engine"]


@contextmanager
def session(binary, files, params):
    # Offline audit reconstructs the independent expectations only.
    if binary is None:
        yield None
        return
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name, data in files.items():
            (work / name).parent.mkdir(exist_ok=True, parents=True)
            (work / name).write_text(data)
        with launch(work, [binary, "--session-v1"]) as child:
            try:
                yield Run(binary, child, work, list(files), params)
                finish(child, 1)  # At least one rejected request in every session.
            finally:
                if child.poll() is None:
                    child.kill()


def fault(rows, trace, index, pin, primary, instance, params):
    row = rows[index-1]
    phase = "before" if index != 1025 and "before" in row else "after"
    key = "before" if phase == "before" else "expect"
    actual = row[key][pin]
    bad = row | {key: row[key] | {pin: actual ^ 1}}
    # A malformed next record must not hide the first error in a buffered batch.
    stimulus = lines(rows[:index-1]) + encoded(bad) + b"{\n"
    prefix = lines(trace[:index-1])
    event = dict(kind="sample", index=index, phase=phase, signal=pin, inputs=row["inputs"],
                 expected=actual ^ 1, actual=actual)
    diagnostic = dict(code="E_MISMATCH", instance=instance, params=params, primary=primary,
                      secondary=span(STIMULUS, index, 1, encode(bad)), event=event)
    detail = (f"sample {index} phase={phase} signal={pin} expected={actual ^ 1} actual={actual} "
              f"inputs={encode(row['inputs'])} in {instance} ")
    return stimulus, prefix, diagnostic, detail


def mismatch_case(case, files, compiler):
    pin, line, column, token, params = DRIVES[case.name]
    top = next(iter(files))
    if files[top].splitlines()[line-1][column-1:column-1+len(token)] != token:
        raise ValueError(f"{case.name} driving token changed")
    primary = span(top, line, column, token)
    rows = [dict(inputs=inputs, expect=after, **({"before": before} if before else {}))
            for inputs, before, after in islice(vectors(case), max(BOUNDARIES)+1)]
    trace = observations(rows)
    if len(trace) != max(BOUNDARIES) + 1:
        raise ValueError(f"{case.name}: truncated input stream")
    faults = [fault(rows, trace, i, pin, primary, case.top, params) for i in BOUNDARIES]
    actual = {}
    for engine in ENGINES:
        with session(compiler, files, case.params) as run:
            if run:
                run.success(engine, "sim", rows[:2], trace[:2], False, cli=False)
            for bad, prefix, diagnostic, detail in faults:
                if run:
                    check_failure(*run.invoke(engine, "sim", bad), diagnostic, prefix, detail)
                    actual[engine] = run.success(engine, "sim", rows, trace, True)
                else:
                    actual[engine] = engine
    return dict(samples=len(trace), input_sha256=fingerprint(lines(rows)), actual=actual,
                expected=list(ENGINES), fallback=None, warmup_samples=2, plan_reused_on_repair=True,
                faults=[dict(input_sha256=fingerprint(bad), prefix_sha256=fingerprint(prefix),
                             first=diagnostic) for bad, prefix, diagnostic, _ in faults])


def limitations():
    single = {"rising.xdl": Path("examples/clocks/rising.xdl").read_text()}
    pins = dict(rst_n=0, enable=1, d=1)
    implicit = [dict(inputs=pins, expect=dict(q=0)),
                dict(inputs=pins | dict(rst_n=1), before=dict(q=0), expect=dict(q=1))]
    edge = span("rising.xdl", 1, 8, "EdgeSample")
    yield ("disabled", single, implicit, "sim", "sim", "ORC requires a build with --features llvm-orc",
           edge, "EdgeSample", {}, {})
    explicit = [dict(inputs=pins | dict(clk=c, rst_n=r), expect=dict(q=q))
                for c, r, q in ((0, 0, None), (1, 0, 0), (0, 1, 0), (1, 1, 1))]
    yield "events", single, explicit, "events", "events", EVENTS, edge, "EdgeSample", {}, {}

    bridge = {"level.xdl": Path("examples/clocks/level.xdl").read_text()}
    signals = [json.loads(row) for row in Path("examples/clocks/level.jsonl").read_text().splitlines()]
    for label, mode, reason, at in (("clocks", "events", EVENTS, span("level.xdl", 1, 8, "LevelBridge")),
                                    ("implicit", "sim", EDGE, span("level.xdl", 6, 18, "rising"))):
        yield label, bridge, signals, mode, "events", reason, at, "LevelBridge", {}, {}

    width = {"W": 129}
    carry = [dict(inputs=i, expect=e) for i, e in word_vectors(129)]
    yield ("width", {"word.xdl": WORD}, carry, "sim", "sim", WIDTH,
           span("word.xdl", 2, 8, "a"), "Word", width, width)

    child = {
        "top.xdl": "module Top(in x:uint[128],out y:bit) {inst c = Mid(x=x) drive y = c.y}",
        "mid.xdl": "module Mid(in x:uint[128],out y:bit) {inst d = Leaf(x=x) drive y = d.y}",
        "leaf.xdl": ("module Leaf[W:pos=128](in x:uint[W],out y:bit) {\n"
                     " let wide = x +& x\n drive y = bit_at(wide,W) }"),
    }
    probes = [dict(inputs=dict(x=x), expect=dict(y=x >> 127))
              for x in (0, 2**127-1, 2**127, 2**128-1)]
    yield ("child", child, probes, "sim", "sim", WIDTH, span("leaf.xdl", 2, 6, "wide"),
           "Top.c.d", {}, {"W": 128})


def report(hashes, tools=None):
    sources, faults, rejected = {}, {}, {}
    for suite, frozen in SUITES.items():
        for case in workloads(suite):
            # The recorded driver spans refer to the original source layout.
            paths = (path.relative_to(Path.cwd()) for path in case.sources)
            files = {str(path): original(path).read_text() for path in paths}
            sources.update(files)
            record = mismatch_case(case, files, tools and tools["compiler"])
            faults[case.name] = record | dict(frozen_sha256=frozen[case.name][1])
    if list(faults) != list(DRIVES):
        raise ValueError("incomplete engine error suite")

    for name, files, rows, mode, retry, detail, primary, instance, params, resolved in limitations():
        tool = "standalone" if name == "disabled" else "compiler"
        sources.update(files)
        trace = observations(rows, retry)
        diagnostic = dict(code="E_TARGET", instance=instance, params=resolved, primary=primary,
                          secondary=None, event=None)
        with session(tools and tools[tool], files, params) as run:
            actual = "interpreter"
            if run:
                for hit in (False, True):
                    check_failure(*run.invoke("orc", mode, lines(rows)), diagnostic, b"", detail)
                    # The retry is a separate user request, never a silent switch.
                    actual = run.success("interpreter", retry, rows, trace, hit)
        rejected[name] = dict(build=tool, requested="orc", mode=mode, first=diagnostic,
                              samples=len(trace), input_sha256=fingerprint(lines(rows)),
                              fallback=dict(reason=detail, mode=retry, explicit=True,
                                            expected="interpreter", actual=actual))
    return dict(**hashes, paths=["cli", "session-v1"], faults=faults, rejected=rejected,
                sources={k: fingerprint(v.encode()) for k, v in sources.items()})


def validate(path):
    data = json.loads(path.read_text(), object_pairs_hook=_unique_object)
    hashes = {k: data[k] for k in ("compiler", "standalone")}
    if (hashes["compiler"] == hashes["standalone"]
            or any(not re.fullmatch("[a-f0-9]{64}", v) for v in hashes.values())
            or encode(report(hashes)) != encode(data)):
        raise ValueError("incorrect builds, changed references or incomplete failure coverage")
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path)
    parser.add_argument("--standalone", type=Path)
    out = parser.add_mutually_exclusive_group(required=True)
    out.add_argument("--json", type=Path)
    out.add_argument("--summary", type=Path)
    args = parser.parse_args()
    if args.json:
        if not args.compiler or not args.standalone or args.json.suffix != ".json":
            parser.error("supply both binaries and a .json file")
        tools = {k: getattr(args, k).resolve(strict=True) for k in ("compiler", "standalone")}
        if args.json.exists() and any(args.json.samefile(v) for v in tools.values()):
            parser.error("output would overwrite a binary")
        hashes = {k: digest(v) for k, v in tools.items()}
        data = report(hashes, tools)
        if hashes != {k: digest(v) for k, v in tools.items()}:
            raise ValueError("compiler changed during verification")
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n")
    data = validate(args.summary or args.json)
    count = sum(len(value["faults"]) for value in data["faults"].values())
    print(f'{count} mismatches per engine, {len(data["rejected"])} E_TARGET cases with explicit '
          'interpreter retries, CLI and warm session-v1')


if __name__ == "__main__":
    main()
