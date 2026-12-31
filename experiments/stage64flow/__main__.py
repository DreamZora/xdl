"""Check all events through the interpreter, both RTLs and both direct netlists."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil

from xumi_tools.coverage import require
from xumi_tools.replay import pack
from ..stage5.runner import edit
from ..stage7a.runner import check_hierarchy, invoke
from ..stage7d.measure import digest
from ..stage8c import bench
from ..stage8c.hardware import FILES
from ..syntax.verify_rtl import check_language, run, yosys_read
from . import DUT, HERE, SOURCES, export, reference


FAULTS = {
    "empty_bypass": ("EventQueue.xum", "drive valid = present", "drive valid = present | offer"),
    "replace_full": ("EventQueue.xum", "let room = count != 3", "let room = (count != 3) | consume"),
    "double_count": ("EventQueue.xum", "(push & !pop)", "push"),
    "count_blocked": ("BufferedMeter.xum", "offer & queue.ready", "offer & 1"),
    "drop_blocked": ("Toggle.xum", "waiting & take", "waiting & 1"),
}


def interpret(work, command, vectors, size, original):
    trace = run(work, *command, "--events", vectors.resolve(), "--batch-size", "47", "--known-bits")
    lines = trace.splitlines()
    summary = dict(events=size, checked=size if original else 0, engine="interpreter", status="ok")
    require(json.loads(lines.pop()) == summary and len(lines) == size, "wrong event count")
    samples = []
    for n, line in enumerate(lines, 1):
        rec = json.loads(line)
        state = rec["after"]
        require(rec["event"] == n and state.keys() == DUT.outputs.keys(), f"unexpected event {n}")
        words = {}
        for port, width in DUT.outputs.items():
            mask = state[port]["known"]
            require(mask in (0, 2**width - 1), f"partial unknown {port} at event {n}")
            words[port] = state[port]["value"] if mask else None
        samples.append(pack(words, DUT.outputs, True))
    return samples


def hardware(work, command, target, observed):
    """Require the actual faulty samples on every format, even after the first mismatch."""
    file = FILES[target]
    run(work, *command, "--emit", target, "-o", file)
    if target in ("v", "sv"):
        check_language(work, target)
        load = f"{yosys_read(target)}; proc"
        raw = file
    else:
        load = f"read_rtlil {file}"
        raw = "raw.v"
    run(work, "yosys", "-qp", f"{load}; hierarchy -check -top {DUT.top}; check -assert; "
        f"write_json design.json; write_verilog -noattr raw.v; synth -top {DUT.top} -flatten; "
        "check -assert; scc -expect 0; select -assert-none t:$mem*; write_verilog -noattr synth.v")
    check_hierarchy(json.loads((work / "design.json").read_bytes())["modules"],
                    {DUT.top: {"queue": "EventQueue", "link": "Toggle"}, "EventQueue": {}, "Toggle": {}},
                    netlist=True)
    for source in (raw, "synth.v"):
        mode = "-g2012" if source.endswith(".sv") else "-g2001"
        run(work, "iverilog", mode, "-s", "tb", "-o", "bench", source, "bench.v")
        rows = run(work, "vvp", "bench").splitlines()
        require(rows.pop() == "PASS", f"{target} {source}: simulation incomplete")
        for n, (actual, want) in enumerate(zip(rows, observed, strict=True), 1):
            require(actual == want, f"{target} {source} event {n}: wanted {want}, got {actual}")
    return dict(raw=digest(work / file), synthesized=digest(work / "synth.v"))


def trial(root, compiler, name, events):
    work = root / name
    work.mkdir()
    original = name == "original"
    sources = {}
    for source in SOURCES:
        body = source.read_text()
        if not original and FAULTS[name][0] == source.name:
            body = edit(body, *FAULTS[name][1:])
        (work / source.name).write_text(body)
        sources[source.name] = digest(work / source.name)
    command = [compiler, "BufferedMeter.xum", "--lib", "EventQueue.xum", "--lib", "Toggle.xum"]
    vectors = root / ("vectors.jsonl" if original else "stimuli.jsonl")
    observed = interpret(work, command, vectors, len(events), original)
    wrong = []
    for n, ((_, expected), actual) in enumerate(zip(events, observed, strict=True), 1):
        bits = pack(expected, DUT.outputs, True)
        if bits != actual:
            wrong.append(dict(event=n, expected=bits, actual=actual))
    require(bool(wrong) != original, f"unexpected result for {name}")
    bench.prepare(work, DUT, events)
    files = {target: hardware(work, command, target, observed) for target in FILES}
    if original:
        link = work / "Toggle.xum"
        link.write_text(edit(link.read_text(), "arrived != ack", "req != ack"))
        failed = invoke(work, command, "--emit", "rtlil")
        require(failed.returncode == 1 and "E_CDC" in failed.stderr and not failed.stdout, failed.stderr)
        shutil.copyfile(SOURCES[-1], link)
    return dict(sources=sources, files=files, first=wrong[0] if wrong else None, errors=len(wrong),
                samples_sha256=sha256("".join(observed).encode()).hexdigest())


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    root = args.out
    root.mkdir(parents=True)
    events, stats = reference()
    export(root, events)
    (root / "stimuli.jsonl").write_text("".join(json.dumps(dict(inputs=i))+"\n" for i, _ in events))
    cases = {}
    result = dict(events=len(events), transfers=stats, compiler=digest(compiler),
                  vectors_sha256=digest(root / "vectors.jsonl"), contract_sha256=digest(root / "contract.json"),
                  cases=cases, direct_crossing="E_CDC",
                  tools={cmd: digest(Path(shutil.which(cmd))) for cmd in ("iverilog", "vvp", "yosys", "yosys-abc")})
    for name in ("original", *FAULTS):
        case = cases[name] = trial(root, compiler, name, events)
        print(name, case["first"], case["errors"], flush=True)
    print(len(events), stats)
    (root / "results.json").write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    if args.compare:
        prior = json.loads((HERE / "results.json").read_bytes())
        require(dict(prior, compiler=result["compiler"]) == result, "changed buffered event replay")


if __name__ == "__main__":
    main()
