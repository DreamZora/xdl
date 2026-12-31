"""Paired edits in the same quantizer. Time through full V1 response decoding."""
import argparse
from contextlib import ExitStack
from fractions import Fraction
import json
from pathlib import Path
import platform
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ...conv.edits.session import session
from ...conv.quant.__main__ import SOURCE, prepare
from ...stage5.runner import edit
from ...stage7d.check_session import request
from ...stage7d.interactive import percentiles
from ...stage7d.long_session import encode
from ...stage7d.measure import digest
from .build import ROOT, compiler
from .hardware import checksum

DECL = {"baseline": "let zero = wide & 0", "unchanged": "let zero = wide & 0",
        "local": "let zero: uint[34] = 0", "literal": "let zero = 0u34"}
SAMPLES = [(x, lane) for lane in range(5) for x in (-11000, -256, -128, 0, 127, 384, 10880)]
MSG = dict(version=1, top=SOURCE.name, libs=[], emit=["sv", "v"], sim="vectors.jsonl")


def expected(bias):
    trace = []
    for i, (x, lane) in enumerate(SAMPLES, 1):
        total = x + [bias, -128, 127, -127, 0][lane]
        value = min(127, max(-128, round(Fraction(total*3, 256))))
        trace.append(dict(sample=i, before=None, after=dict(q=value & 255)))
    return trace + [dict(engine="interpreter", checked=0, status="ok", samples=len(SAMPLES))]


def checked(reply, bias):
    if (reply["ok"] is not True or reply["rebuilt"] != ["Quant"] or reply["reused"]
            or reply["plan_reused"] is not False or set(reply["artifacts"]) != {"sv", "v"}
            or encode(reply["trace"]) != encode(expected(bias))):
        raise ValueError("unexpected cache behavior, output trace or artifact set")
    return checksum(encode(reply))


def source(mode, bias):
    text = SOURCE.read_text().replace(DECL["baseline"], DECL[mode])
    return edit(text, "lane == 0 ? 128", f"lane == 0 ? {bias}") if bias != 128 else text


def run(work, rounds):
    binaries = dict(baseline=ROOT/"target/release/xumi", candidate=compiler(False))
    identities = {k: digest(p) for k, p in binaries.items()}
    stats = {mode: dict(cold=[], warm=[]) for mode in DECL}
    checks, processes = {}, {}
    with ExitStack() as stack:
        for mode in DECL:
            path = work / mode
            path.mkdir()
            prepare(path, SAMPLES)
            binary = binaries["baseline" if mode == "baseline" else "candidate"]
            proc = stack.enter_context(session(path, binary))
            processes[mode] = proc, binary
            (path / SOURCE.name).write_text(source(mode, 128))
            checks[mode] = {128: checked(request(proc, MSG), 128)}

        for i in range(rounds):
            start = i % len(DECL)
            modes = list(DECL)
            bias = 128 if i % 2 else 384
            for j, mode in enumerate(modes[start:] + modes[:start]):
                path = work / mode
                proc, binary = processes[mode]
                text = source(mode, bias)
                for lifetime in (("cold", "warm") if (i//4+j) % 2 else ("warm", "cold")):
                    begin = perf_counter_ns()
                    (path / SOURCE.name).write_text(text)
                    if lifetime == "cold":
                        with session(path, binary) as new:
                            reply = request(new, MSG)
                            elapsed = perf_counter_ns() - begin
                    else:
                        reply = request(proc, MSG)
                        elapsed = perf_counter_ns() - begin
                    stats[mode][lifetime].append(elapsed)
                    signature = checked(reply, bias)
                    if checks[mode].setdefault(bias, signature) != signature:
                        raise ValueError(f"{i} {mode}: inconsistent response")
    if identities != {k: digest(p) for k, p in binaries.items()}:
        raise ValueError("compiler changed during sampling")
    if checks["baseline"] != checks["unchanged"]:
        raise ValueError("unchanged project response differs")
    return dict(sha256=identities, rounds=rounds, ns=stats, responses=checks,
                python=platform.python_version(), kernel=platform.release(),
                sources={m: [checksum(source(m, b)) for b in (128, 384)] for m in DECL})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--summary", type=Path)
    mode.add_argument("--json", type=Path)
    args = parser.parse_args()
    if args.summary:
        data = json.loads(args.summary.read_text())
    else:
        with TemporaryDirectory() as tmp:
            data = run(Path(tmp), 101)
        if args.json:
            if args.json.resolve() in (ROOT/"target/release/xumi", compiler(False)):
                parser.error("use a separate report path")
            args.json.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    for name, values in data["ns"].items():
        print(name, "cold/warm P50/P95 ms", *(round(t/1e6, 3) for mode in ("cold", "warm")
                                              for t in percentiles(values[mode])))


if __name__ == "__main__":
    main()
