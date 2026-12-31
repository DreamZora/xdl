"""Replay independent events across four logical outputs and an optional mapped design."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import shutil

from extensions.ihp.sg13g2.engine.timing.sg13g2 import LIBRARIES, LIBRARY_PREFIX, REGISTER
from xumi_tools.coverage import require
from ..stage5.runner import edit
from ..stage7a.runner import invoke
from ..stage7d.measure import digest
from ..stage8c import bench
from ..stage8c.hardware import FILES
from ..syntax.verify_rtl import check_language, run, yosys_read
from . import DUT, HERE, PROJECT, reference


FAULTS = {
    "drop": ("Toggle.xum", "waiting & take", "waiting & 1"),
    "busy": ("Toggle.xum", "drive ready = space", "drive ready = space | req"),
    "count": ("EventMeter.xum", "take & link.pending", "link.pending"),
}


def outputs(values):
    return "".join("x"*n if values[k] is None else f"{values[k]:0{n}b}" for k, n in DUT.outputs.items())


def interpret(work, command, events, clean):
    rows = [dict(inputs=i, expect=o) if clean else dict(inputs=i) for i, o in events]
    (work / "events.jsonl").write_text("".join(json.dumps(r)+"\n" for r in rows))
    logs = run(work, *command, "--events", "events.jsonl", "--batch-size", "47", "--known-bits").splitlines()
    summary = json.loads(logs.pop())
    require(summary == dict(checked=len(events) if clean else 0, engine="interpreter",
                            events=len(events), status="ok"), summary)
    result = []
    for n, line in enumerate(logs, 1):
        rec = json.loads(line)
        raw = rec["after"]
        require(rec["event"] == n and raw.keys() == DUT.outputs.keys(), "event ordering or signal set")
        rendered = {}
        for name, width in DUT.outputs.items():
            mask = raw[name]["known"]
            require(mask in (0, (1 << width)-1), f"partial unknown value {name} at event {n}")
            rendered[name] = raw[name]["value"] if mask else None
        result.append(outputs(rendered))
    return result


def replay(work, rtl, expected):
    mode = "-g2012" if rtl.endswith(".sv") else "-g2001"
    run(work, "iverilog", mode, "-s", "tb", "-o", "bench", rtl, "bench.v")
    lines = run(work, "vvp", "bench").splitlines()
    require(lines.pop() == "PASS", "missing simulation footer")
    for n, (actual, want) in enumerate(zip(lines, expected, strict=True), 1):
        require(actual == want, f"{rtl} event {n}: expected {want}, got {actual}")


def hardware(work, command, target, expected):
    file = FILES[target]
    run(work, *command, "--emit", target, "-o", file)
    direct = target in ("rtlil", "gates")
    if direct:
        load = f"read_rtlil {file}"
        raw = "raw.v"
    else:
        check_language(work, target)
        load = f"{yosys_read(target)}; proc"
        raw = file
    run(work, "yosys", "-qp", f"{load}; hierarchy -check -top {DUT.top}; check -assert; "
        f"write_verilog -noattr raw.v; synth -top {DUT.top} -flatten; check -assert; "
        "scc -expect 0; write_verilog -noattr synthesized.v")
    replay(work, raw, expected)
    replay(work, "synthesized.v", expected)
    return dict(output=digest(work / file), synthesized=digest(work / "synthesized.v"))


def device(work, mapped, libs, expected):
    shutil.copyfile(mapped, work / "mapped.v")
    views = {}
    for corner, checksum in LIBRARIES.items():
        shutil.copyfile(libs / f"{LIBRARY_PREFIX}{corner}.lib", work / "view.lib")
        require(digest(work / "view.lib") == checksum, "wrong Liberty")
        run(work, "yosys", "-qp", "read_liberty -ignore_miss_func view.lib; read_verilog mapped.v; "
            f"hierarchy -check -top {DUT.top}; check -assert; write_verilog -noattr model.v")
        replay(work, "model.v", expected)
        instances = Counter(re.findall(r'\.scope module, "[^"]+" "([^"]+)"', (work / "bench").read_text()))
        require(instances[REGISTER["cell"]] == 12, "incomplete mapped state")
        views[corner] = dict(library=checksum, model=digest(work / "model.v"), instances=instances)
    return dict(netlist=digest(work / "mapped.v"), views=views)


def trial(root, compiler, name, events):
    work = root / name
    work.mkdir()
    clean = name == "original"
    sources = {}
    for src in ("EventMeter.xum", "Toggle.xum"):
        body = (PROJECT / src).read_text()
        if not clean and FAULTS[name][0] == src:
            body = edit(body, *FAULTS[name][1:])
        (work / src).write_text(body)
        sources[src] = digest(work / src)
    command = [compiler, "EventMeter.xum", "--lib", "Toggle.xum"]
    observed = interpret(work, command, events, clean)
    mismatches = [dict(event=n, expected=outputs(want), actual=actual)
                  for n, ((_, want), actual) in enumerate(zip(events, observed, strict=True), 1)
                  if outputs(want) != actual]
    require(bool(mismatches) != clean, "unexpected protocol result")
    bench.prepare(work, DUT, events)
    files = {key: hardware(work, command, key, observed) for key in FILES}
    if clean:
        file = work / "Toggle.xum"
        file.write_text(edit(file.read_text(), "arrived != ack", "req != ack"))
        failed = invoke(work, command, "--emit", "rtlil")
        require(failed.returncode == 1 and not failed.stdout and "E_CDC" in failed.stderr, failed.stderr)
        shutil.copyfile(PROJECT / "Toggle.xum", file)
    return dict(sources=sources, first=mismatches[0] if mismatches else None, errors=len(mismatches),
                stimuli=digest(work / "events.bin"), files=files), observed


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--mapped", type=Path)
    cli.add_argument("--liberty", type=Path)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    if bool(args.mapped) != bool(args.liberty):
        cli.error("--mapped requires --liberty and vice versa")
    compiler = args.compiler.resolve(strict=True)
    args.out.mkdir(parents=True)
    events, stats = reference()
    cases = {}
    report = dict(events=len(events), transfers=stats, compiler=digest(compiler), cases=cases,
                  bypass="E_CDC", device="not_run",
                  tools={cmd: digest(Path(shutil.which(cmd))) for cmd in ("iverilog", "vvp", "yosys", "yosys-abc")})
    for name in ("original", *FAULTS):
        cases[name], observed = trial(args.out, compiler, name, events)
        if name == "original" and args.mapped:
            report["device"] = device(args.out / name, args.mapped, args.liberty, observed)
        print(name, cases[name]["first"], "errors", cases[name]["errors"])
    print(len(events), stats, "mapped:", bool(args.mapped))
    (args.out / "results.json").write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")
    if args.compare:
        prior = json.loads((HERE / "results.json").read_bytes())
        require(dict(prior, compiler=report["compiler"]) == report, "changed CDC replay")


if __name__ == "__main__":
    main()
