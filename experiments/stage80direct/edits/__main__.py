"""Grade a fresh edit with a direct, single-root checked comparator."""
import argparse
from collections import Counter
from difflib import unified_diff
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from ...stage78lang.replay import call, digest, fingerprint, require
from ...stage80fourth.__main__ import software
from ...stage80select.__main__ import hardware, identify, tools
from .. import ORIGINAL, prepare_snapshot
from . import HERE, ORDER, STAGES


def inspect(work, cmd, case, library):
    sig = json.loads(call(work, *cmd, "--emit", "signature"))
    require(sig["module"] == case.name and not sig["parameters"], sig)
    for side, pins in (("inputs", case.inputs), ("outputs", case.outputs)):
        require({k: p["width"] for k, p in sig[side].items()} == pins, sig)
        for pin, w in pins.items():
            require(sig[side][pin]["type"] == ("bit" if w == 1 else f"uint[{w}]"), pin)

    ir = json.loads(call(work, *cmd, "--emit", "ir"))
    units = ir.get("definitions", {case.name: ir})
    top = units[case.name]
    require(all(not u["domains"] and not u["latch"] for u in units.values()), case.key)
    for pin in case.outputs:
        if pin == "echo" or library:
            node = top["nodes"][top["signals"][pin]["drive"]]
            require(node["op"] == "ref" and node["signal"] == ("tag" if pin == "echo" else "pick."+pin), pin)
    if library:
        component = "XMux" if case.w else "XOneHotDecode"
        pick = units[top["instances"]["pick"]["definition"]]
        check = units[pick["instances"]["check"]["definition"]]
        for unit, name, params in [(pick, component, case.params), (check, "XIndexValid", dict(N=case.n))]:
            require(unit["module"] == "std$coding$$"+name and unit["parameters"] == params and
                    Path(unit["source"]) == library/"std"/(name+".xdl"), name)
    else:
        require(len(units) == 1 and not top.get("instances"), case.key)
    nodes = [n for u in units.values() for n in u["nodes"]]
    return dict(definitions=len(units), nodes=len(nodes), widest=max(n["width"] for n in nodes))


def evaluate(work, compiler, orc, case, stage, style, library):
    source = HERE/stage/style/(case.name+".xdl")
    shutil.copyfile(source, work/source.name)
    cmd = [compiler, source.name]
    if library:
        cmd.extend(["--library-root", library])
    start = (HERE/"start"/style/source.name).read_text().splitlines()
    diff = list(unified_diff(start, source.read_text().splitlines(), n=0))[2:]
    row = dict(source=digest(source), ir=inspect(work, cmd, case, library),
               added=sum(s.startswith("+") for s in diff), removed=sum(s.startswith("-") for s in diff))
    rows = [(bits, case.expect(bits)) for bits in case.inputs_text()]
    row.update(software(work, cmd, orc, case, rows, stage == "first"))
    require(row["source"] == digest(work/source.name), source)
    for fmt, flag in (("v", "-g2005"), ("sv", "-g2012")):
        (work/("dut."+fmt)).write_text(call(work, *cmd, "--emit", fmt))
        call(work, "iverilog", flag, "-tnull", "-s", case.name, "dut."+fmt)
    row["hardware"] = hardware(work, cmd, case, rows)
    require(next(reversed(row["hardware"])) == "gates", "unexpected replay order")
    cells = json.loads((work/"cells.json").read_bytes())["modules"][case.name]["cells"]
    row["gates"] = Counter(c["type"] for c in cells.values() if c["type"] != "$scopeinfo")
    for fmt, hw in row["hardware"].items():
        for phase in ("pre", "post"):
            require(hw[phase] == dict(trace=row["events"], lost={}), (case.key, fmt, phase, hw[phase]))
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("compiler", "orc"):
        parser.add_argument("--"+name, type=Path, required=True)
    args = parser.parse_args()
    compiler, orc = (p.resolve(strict=True) for p in (args.compiler, args.orc))
    report = dict(identity=identify(compiler, orc), task=digest(HERE/"TASK.md"), tools=tools(), cases={})
    with TemporaryDirectory() as tmp:
        library = Path(tmp)/"trial"
        hashes = prepare_snapshot(ORIGINAL, library)
        report["candidate"] = fingerprint(hashes)
        for stage, cases in STAGES.items():
            for name, style in ORDER:
                case, = [c for c in cases if c.name == name]
                with TemporaryDirectory() as job:
                    key = "/".join((stage, name, style))
                    report["cases"][key] = evaluate(Path(job), compiler, orc, case, stage, style,
                                                    library if style == "library" else None)
        require(all(digest(library/p) == sha for p, sha in hashes.items()), "library changed")
    require(report["identity"] == identify(compiler, orc), "program changed")
    print(json.dumps(report, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
