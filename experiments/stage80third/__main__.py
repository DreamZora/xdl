"""Replay both sealed consumers against explicit XDL, RC2 and the frozen candidate."""
import argparse
from collections import Counter
from functools import cache
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from ..stage78lang.replay import call, digest, fingerprint, interpreter, require
from ..stage80extend import FORMATS
from ..stage80select import Case, compare, unpack
from ..stage80select.__main__ import hardware, identify, tools
from ..stage80select.checked import LIBRARY, roots, verify_units
from . import FROZEN, HERE, PADS, TASKS

VERSIONS = ("explicit", "original", "dual")
SEALED = {
    "__init__.py": "1a3ccacc56625cd516c517b7f801f2533f318a29aabe57088e93bacdafd6817d",
    "AlarmBank.xdl": "c5077e82965baed2d6134f678f268af4359111ab657bb5256350a686ee8a32d1",
    "PadCheck.xdl": "08bb4732a35414afa8e30eb4b1ed3d4e6ac98a4e7b6fa5eb615fb721bf003aaa",
}


def source(task, version):
    text = (HERE/(task.name+".xdl")).read_text()
    if version == "explicit":
        return text
    lib = {"original": "std.coding", "dual": "checked.select"}[version]
    start = text.index("    let a = ")
    if task == PADS:
        end = text.index("    drive delta")
        pick = """    inst pick = C.XMux[N = 5, W = 11](words = patterns, index = fixture)
    let pattern = pick.data_out
"""
    else:
        end = text.index("    let raised")
        pick = """    inst pick = C.XOneHotDecode[N = 11](index = sensor)
    let hot = pick.one_hot
"""
    return (f"import {lib} as C\n\n" + text[:start] + pick
            + "    let supported = pick.valid\n" + text[end:])


def cold(task):
    # Drive the same unmodified top with bit-selective X, without clocking the test register.
    high = sum(task.inputs.values()) - 1
    width = high + 1
    params = []
    outputs = []
    drives = []
    for pin, w in task.inputs.items():
        expr = f"slice(pins, {high}, {high-w+1})" if w > 1 else f"bit_at(pins, {high})"
        params.append(f"{pin} = {expr}")
        high -= w
    for pin, w in task.outputs.items():
        kind = f"uint[{w}]" if w > 1 else "bit"
        outputs.append(f"out {pin}: {kind}")
        drives.append(f"drive {pin} = dut.{pin}")
    return f"""module Cold(
    in clk: clock, in rst: bit,
    in payload: uint[{width}], in mask: uint[{width}],
    {", ".join(outputs)}
) {{
    sync rising(clk) reset high(rst) {{
        reg cold: uint[{width}] = 0
        let pins = payload | (cold & mask)
        inst dut = {task.name}({", ".join(params)})
        next cold = cold
        {"\n        ".join(drives)}
    }}
}}
"""


def bind(work, cmd, task, checked, version):
    sig = json.loads(call(work, *cmd, "--emit", "signature"))
    require(sig["module"] == task.name and not sig["domains"] and not sig["latch"], sig)
    for side, pins in (("inputs", task.inputs), ("outputs", task.outputs)):
        require({p: info["width"] for p, info in sig[side].items()} == pins, sig)
        for name, w in pins.items():
            require(sig[side][name]["type"] == ("bit" if w == 1 else f"uint[{w}]"), name)
    ir = json.loads(call(work, *cmd, "--emit", "ir"))
    units = ir.get("definitions", {task.name: ir})
    top = units[task.name]
    if version == "explicit":
        require(not top.get("instances") and len(units) == 1, top)
    else:
        case = Case(task.n, 11 if task == PADS else 0)
        child = units[top["instances"]["pick"]["definition"]]
        verify_units(units, child, case, cmd[0], checked)
        expected = 2 + int(task != PADS) + 2*int(bool(checked))
        require(len(units) == expected, list(units))
        if task != PADS:
            original = units[child["instances"]["pick"]["definition"]] if checked else child
            pad = units[original["instances"]["addr"]["definition"]]
            require(pad["module"] == "std$coding$$XPad64" and pad["parameters"] == {"W": 4}
                    and Path(pad["source"]) == cmd[0].parent/"stdlib/std/XPad64.xdl", pad["source"])
    require(all(not u.get("domains") and not u.get("latch") for u in units.values()), task.name)
    nodes = [node for u in units.values() for node in u["nodes"]]
    return dict(definitions=sorted(units), nodes=len(nodes), max_width=max(n["width"] for n in nodes))


def replay(work, cmd, engine, known):
    records = [json.loads(line) for line in call(work, *cmd).splitlines()]
    require(records.pop() == dict(status="ok", checked=len(known), samples=len(known), engine=engine),
            (engine, "engine mismatch"))
    for i, (record, row) in enumerate(zip(records, known, strict=True), 1):
        require(record == dict(sample=i, before=None, after=row["expect"]), (record, row))
    return fingerprint(records)


def diagnose(work, cmd, text, fault, known):
    old, new, first, pin, want, got = fault
    require(text.count(old) == 1, old)
    mutant = text.replace(old, new)
    path = work/cmd[1]
    path.write_text(mutant)
    run = subprocess.run(cmd, cwd=work, capture_output=True, text=True, timeout=30)
    err = run.stderr.strip()
    match = re.fullmatch(
        re.escape(path.name) + r":(\d+):(\d+): E_MISMATCH: "
        + f"sample {first} phase=after signal={pin} expected={want} actual={got} "
        + r"inputs=(\{.*\}) in " + path.stem + r" \{\} \(end column (\d+)\)", err)
    require(run.returncode == 1 and match and json.loads(match[3]) == known[first-1]["inputs"], err)
    line = mutant.splitlines()[int(match[1])-1]
    require(line.strip().startswith(f"drive {pin} = ") and
            1 <= int(match[2]) < int(match[4]) <= len(line)+1, err)
    for sample, output in enumerate(run.stdout.splitlines(), 1):
        require(sample < first and json.loads(output) == dict(sample=sample, before=None,
                after=known[sample-1]["expect"]), output)
    path.write_text(text)
    return err


def structure(work, task, fmt, cost):
    """Rebuild the recorded netlist for a cell breakdown and a longest path per output."""
    call(work, "yosys", "-q", "-p",
         f"{FORMATS[fmt]} dut.{fmt}; hierarchy -check -top {task.name}; proc; check -assert; "
         "synth -flatten -noabc; check -assert; scc -expect 0; write_json detail.json")
    module = json.loads((work/"detail.json").read_bytes())["modules"][task.name]
    drivers = {cell["connections"]["Y"][0]: cell for cell in module["cells"].values()
               if cell["type"] != "$scopeinfo"}
    counts = Counter(cell["type"][2:-1] for cell in drivers.values())

    def longest(paths):
        return max(paths, key=lambda p: (len(p), p))

    @cache
    def path(bit):
        if bit not in drivers:
            return []
        cell = drivers[bit]
        prior = longest(path(bits[0]) for p, bits in cell["connections"].items() if p != "Y")
        return prior + [cell["type"][2:-1]]

    paths = {pin: longest(path(b) for b in module["ports"][pin]["bits"]) for pin in task.outputs}
    require(sum(counts.values()) == cost["combinational"]
            and len(longest(paths.values())) == cost["depth"], (counts, paths, cost))
    return dict(cells=counts, paths=paths)


def verify(work, task, version, compiler, orc, software):
    path = work/(task.name+".xdl")
    text = source(task, version)
    path.write_text(text)
    checked = None
    if version == "dual":
        checked = work/"library"
        (checked/"checked").mkdir(parents=True)
        for src, sha in FROZEN.items():
            target = checked/"checked"/Path(src).name
            target.write_bytes((LIBRARY/src).read_bytes())
            require(digest(target) == sha, src)
    args = [] if version == "explicit" else roots(compiler, checked)
    cmd = [compiler, path.name, *args]
    report = bind(work, cmd, task, checked, version)
    rows = list(task.rows())
    known = [dict(inputs=unpack(task.inputs, bits), expect=unpack(task.outputs, want))
             for bits, want in rows if "x" not in bits]
    (work/"known.jsonl").write_text("".join(json.dumps(row)+"\n" for row in known))
    report.update(source=digest(path), lines=len(text.splitlines()), vectors=fingerprint(rows),
                  rows=len(rows), known=len(known),
                  invalid=sum(row["inputs"][next(reversed(task.inputs))] >= task.n for row in known))
    for engine, exe in (("interpreter", compiler), ("orc", orc)):
        run = [exe, *cmd[1:], "--sim", "known.jsonl", "--engine", engine]
        trace = replay(work, run, engine, known)
        faults = {}
        for label, fault in task.faults.items():
            faults[label] = diagnose(work, run, text, fault, known)
            require(replay(work, run, engine, known) == trace, (engine, label))
        report[engine] = dict(trace=trace, faults=faults, restored=len(faults))

    (work/"Cold.xdl").write_text(cold(task))
    events = [(dict(clk=0, rst=0, mask=int("".join("1" if b == "x" else "0" for b in bits), 2),
                    payload=int(bits.replace("x", "0"), 2)), None) for bits, _ in rows]
    trace = interpreter(work, [compiler, "Cold.xdl", "--lib", path.name, *args], task.outputs, events)
    report["events"] = dict(trace=fingerprint(trace), lost=compare(task, rows, trace))
    phases = [report["events"]]
    if not software:
        report["hardware"] = hardware(work, cmd, task, rows)
        for fmt, data in report["hardware"].items():
            data["structure"] = structure(work, task, fmt, data["cost"])
        phases.extend(data[phase] for data in report["hardware"].values() for phase in ("pre", "post"))
    if version == "dual":
        require(all(not p["lost"] and p["trace"] == phases[0]["trace"] for p in phases), phases)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("compiler", "orc"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--software", action="store_true", help="skip hardware in a smoke test")
    args = parser.parse_args()
    compiler, orc = (p.resolve(strict=True) for p in (args.compiler, args.orc))
    require(all(digest(HERE/p) == sha for p, sha in SEALED.items()), "sealed task drift")
    report = dict(identity=identify(compiler, orc), sealed=SEALED, candidate=FROZEN, tasks={})
    if not args.software:
        report["tools"] = tools()
    for task in TASKS:
        results = report["tasks"][task.name] = {}
        for version in VERSIONS:
            with TemporaryDirectory() as tmp:
                results[version] = verify(Path(tmp), task, version, compiler, orc, args.software)
    require(report["identity"] == identify(compiler, orc), "kit changed")
    print(json.dumps(report, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
