"""One isolated project, one oracle, independent executions on applicable paths."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...stage5.runner import edit
from ...stage6a.oracle import _check
from ...stage7a.runner import invoke, success
from ...stage7d.measure import digest
from ...round2.known.observe import observe, references
from ...round2.resources.report import TARGETS
from . import STRIP, LOG, ports
from .build import executable
from .hardware import replay, word
from .oracle import logged, strip, FAULTS, LOG_FAULTS


def files_for(style, width, log, fault=None):
    source = STRIP
    if style in ("typed", "suffix", "stale"):
        typed = style == "typed"
        source = edit(source, "        let zero = wide & 0\n", "")
        source = edit(source, "let bias =", "let bias: uint[11] =" if typed else "let bias =")
        source = edit(source, "? zero :", "? 0 :" if typed else "? 0u11 :")
        replacement = "let stride: uint[W] = 5" if typed else f"let stride = 5u{4 if style=='stale' else width}"
        source = edit(source, "let stride = (addr & 0) +% 5", replacement)
    elif style != "explicit":
        raise ValueError(style)
    files = {"Strip.xdl": source}
    if log:
        files["ScaleLog.xdl"] = LOG
    if fault:
        path = "ScaleLog.xdl" if log else "Strip.xdl"
        before, after, _ = (LOG_FAULTS if log else FAULTS)[fault]
        files[path] = edit(files[path], before, after)
    return files


def project(work, files, width):
    for path, text in files.items():
        (work / path).write_text(text)
    if "ScaleLog.xdl" in files:
        return ["ScaleLog.xdl", "--lib", "Strip.xdl"]
    return ["Strip.xdl", "-P", f"W={width}"]


def artifacts(work, binary, args):
    artifacts = {}
    for t in ("ir", "netmap", *TARGETS):
        data = success(invoke(work, [binary, *args], "--emit", t))
        artifacts[t] = data if t in TARGETS else json.loads(data)
    return artifacts


def simulate(work, args, binary, rows, io, fault):
    data = work / "input.jsonl"
    data.write_text("".join(json.dumps({"inputs": r["inputs"]})+"\n" for r in rows))
    checks = {}
    for engine, suffix in (("interpreter", ""), ("orc", "-orc")):
        cmd = [executable(binary+suffix), *args]
        text = success(invoke(work, cmd, "--sim", data.name, "--engine", engine, "--batch-size", "128"))
        lines = text.splitlines()
        n = len(rows)
        _check(lines.pop(), dict(checked=0, samples=n, engine=engine, status="ok"), "completion")
        for i, (line, row) in enumerate(zip(lines, rows, strict=True), 1):
            after = row["after"].copy()
            if fault and i == fault[0]:
                _, key, want, got = fault
                if after[key] != want:
                    raise ValueError(f"wrong fault expectation {key}: {after}")
                after[key] = got
                # All affected pins on the first divergent edge are still checked.
                if key == "numerator":
                    after.update(nearest=31, code=31)
                if key == "nearest":
                    after.update(code=255)
            _check(line, dict(sample=i, before=row["before"], after=after), f"{engine} sample {i}")
        checks[engine] = fault
    if fault:
        n, key, want, got = fault
        return (n, "after", key, word(want, io.outputs[key]), word(got, io.outputs[key])), checks
    return None, checks


def observe_log(work, args, binary, rows, io, fault):
    data = work / "input.jsonl"
    data.write_text("".join(json.dumps(dict(inputs=row["inputs"] | {"clk": level}))+"\n"
                            for row in rows for level in (0, 1)))
    reference = references(rows, io.outputs)
    checks = {}
    for detailed in (False, True):
        options = ["--events", data.name, "--batch-size", "128"]
        if detailed:
            options.append("--known-bits")
        output = success(invoke(work, [executable(binary), *args], *options))
        diff = observe(output, reference, io.outputs, detailed)
        if fault and detailed:
            if not diff or diff["event"] != 8 or diff["pin"] != "history":
                raise ValueError(f"missing masked difference {diff}")
            if tuple(word(diff[k], 8) for k in ("expected", "actual")) != fault:
                raise ValueError(f"wrong masked difference {diff}")
        elif diff is not None:
            raise ValueError(f"unexpected difference {diff}")
        checks["bits" if detailed else "ordinary"] = dict(bytes=len(output.encode()), first=diff)
    p = invoke(work, [executable(binary+"-orc"), *args], "--sim", data.name, "--engine", "orc")
    if p.returncode != 1 or p.stdout or "E_TARGET:" not in p.stderr or "memory" not in p.stderr:
        raise ValueError("expected memory rejection")
    checks["orc"] = p.stderr.strip()
    return ((4, "after", "history", *fault) if fault else None), checks


def evaluate(style="explicit", width=4, log=False, fault=None, quick=False, historical=False):
    binary = "trial" if historical else "current"
    io = ports(width, log)
    files = files_for(style, width, log, fault)
    rows = list(logged(quick) if log else strip(width, quick))
    expected = None
    if fault:
        expected = (LOG_FAULTS if log else FAULTS)[fault][2]
        rows = rows[:4 if log else expected[0]]
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        args = project(work, files, width)
        hw_fault, sims = (observe_log if log else simulate)(work, args, binary, rows, io, expected)
        art = artifacts(work, executable(binary), args)
        if historical and style == "explicit":
            unpatched = artifacts(work, executable("public"), args)
            if unpatched != art:
                raise ValueError("trial changed original artifact")
        mapped = art["netmap"]
        src = files["Strip.xdl"]
        unit = art["ir"]
        nodes = (sum(len(d["nodes"]) for d in unit["definitions"].values())
                 if log else len(unit["nodes"]))
        result = dict(top=io.name, style=style, width=width, compiler=binary, samples=len(rows),
                      inputs=digest(work / "input.jsonl"), checks=sims, lines=len(src.splitlines()),
                      source_bytes=len(src.encode()), sources=mapped["sources"], nodes=nodes,
                      outputs={t: mapped["outputs"][t]["sha256"] for t in TARGETS})
        if not quick:
            result["hardware"] = replay(work, io, rows, art, hw_fault, fixed_mask=fault == "lost")
        return result
