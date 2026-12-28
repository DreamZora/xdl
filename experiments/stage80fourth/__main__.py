"""Replay the frozen first drafts and their starting points, without editing them."""
import argparse
from collections import Counter
from difflib import unified_diff
import gzip
import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

from ..stage78lang.replay import call, digest, fingerprint, interpreter, require
from ..stage80select import compare, unpack
from ..stage80select.__main__ import hardware, identify, tools
from ..stage80select.checked import LIBRARY, roots, verify_units
from ..stage80select.parameterized import files
from . import HERE, ORDER, STAGES


def edits(source):
    original = (HERE/"start"/source.parent.name/source.name).read_text().splitlines()
    current = source.read_text().splitlines()
    changes = list(unified_diff(original, current, n=0))[2:]
    return dict(added=sum(s.startswith("+") for s in changes),
                removed=sum(s.startswith("-") for s in changes))


def inspect(work, cmd, case, checked):
    sig = json.loads(call(work, *cmd, "--emit", "signature"))
    require(sig["module"] == case.name and not sig["parameters"] and
            not sig["domains"] and not sig["latch"], sig)
    positions = {}
    for side, pins in (("inputs", case.inputs), ("outputs", case.outputs)):
        require({k: p["width"] for k, p in sig[side].items()} == pins, sig)
        for key, width in pins.items():
            pin = sig[side][key]
            require(pin["type"] == ("bit" if key == "valid" else f"uint[{width}]"), pin)
            positions[key] = pin["at"]["line"], pin["at"]["column"]
    order = list(case.inputs)[:-1]+list(case.outputs)[:-1]+["tag", "echo"]
    require(sorted(positions, key=positions.get) == order, positions)

    graph = json.loads(call(work, *cmd, "--emit", "ir"))
    units = graph.get("definitions", {case.name: graph})
    top = units[case.name]

    def direct(pin, origin):
        node = top["nodes"][top["signals"][pin]["drive"]]
        require(node["op"] == "ref" and node["signal"] == origin, (pin, node))

    direct("echo", "tag")
    if checked:
        require(set(top["instances"]) == {"pick"}, top["instances"])
        child = units[top["instances"]["pick"]["definition"]]
        verify_units(units, child, case, cmd[0], checked)
        for pin in case.outputs.keys()-{"echo"}:
            direct(pin, "pick."+pin)
    else:
        require("definitions" not in graph and not top.get("instances"), "explicit branch imported")
    nodes = [n for unit in units.values() for n in unit["nodes"]]
    require(all(not unit["domains"] and not unit["latch"] for unit in units.values()), case.key)
    return dict(definitions=len(units), nodes=len(nodes), widest=max(n["width"] for n in nodes))


def cold(case):
    """Inject X at the caller's actual ports with a separate, unclocked test fixture."""
    width = sum(case.inputs.values())
    outputs = ", ".join(f"out {pin}: "+("bit" if w == 1 else f"uint[{w}]")
                        for pin, w in case.outputs.items())
    assignments = []
    hi = width
    for pin, size in case.inputs.items():
        assignments.append(f"{pin} = slice(pins, {hi-1}, {hi-size})")
        hi -= size
    drives = "\n".join(f"        drive {pin} = dut.{pin}" for pin in case.outputs)
    return f"""module Cold(
    in clk: clock, in rst: bit, in payload: uint[{width}], in mask: uint[{width}],
    {outputs}
) {{
    sync rising(clk) reset high(rst) {{
        reg cold: uint[{width}] = 0
        let pins = payload | (cold & mask)
        inst dut = {case.name}({", ".join(assignments)})
        next cold = cold
{drives}
    }}
}}
"""


def fault_message(case, source, known):
    first = next(i for i, row in enumerate(known) if not row["expect"]["valid"])
    require(first == case.n and known[first]["inputs"]["index"] == case.n, first)
    inputs = json.dumps(known[first]["inputs"], sort_keys=True, separators=(",", ":"))
    line, = [i for i, s in enumerate(source.read_text().splitlines(), 1) if "drive valid = " in s]
    return (f"{source.name}:{line}:19: E_MISMATCH: sample {first+1} phase=after signal=valid "
            f"expected=0 actual=1 inputs={inputs} in {case.name} {{}} (end column 20)")


def software(work, cmd, orc, case, rows, inject):
    known = [dict(inputs=unpack(case.inputs, bits), expect=unpack(case.outputs, want))
             for bits, want in rows if "x" not in bits]
    (work/"known.jsonl").write_text("".join(json.dumps(r)+"\n" for r in known))
    expected = [dict(sample=i, before=None, after=r["expect"]) for i, r in enumerate(known, 1)]
    info = dict(rows=len(rows), known=len(known), vectors=fingerprint(rows),
                invalid=sum(not r["expect"]["valid"] for r in known))
    source = work/cmd[1]
    original = source.read_text()
    for engine, program in (("interpreter", cmd[0]), ("orc", orc)):
        args = [program, *cmd[1:], "--sim", "known.jsonl", "--engine", engine]

        def replay():
            records = [json.loads(line) for line in call(work, *args).splitlines()]
            require(records.pop() == dict(engine=engine, status="ok", samples=len(known),
                                          checked=len(known)), engine)
            for got, want in zip(records, expected, strict=True):
                require(got == want, (got, want))
            return fingerprint(records)

        info[engine] = dict(trace=replay())
        if inject:
            faulty, count = re.subn(r"drive valid = .*", "drive valid = 1", original)
            require(count == 1, "ambiguous valid driver")
            source.write_text(faulty)
            run = subprocess.run(args, cwd=work, capture_output=True, text=True, timeout=30)
            message = run.stderr.strip()
            require(run.returncode == 1 and message == fault_message(case, source, known), message)
            require([json.loads(line) for line in run.stdout.splitlines()] == expected[:case.n],
                    "incorrect prefix before first mismatch")
            source.write_text(original)
            require(replay() == info[engine]["trace"], "failed restore")
            info[engine].update(injected=message, restored=len(known))

    (work/"Cold.xdl").write_text(cold(case))
    pins = [(dict(clk=0, rst=0, mask=int("".join("1" if b == "x" else "0" for b in bits), 2),
                  payload=int(bits.replace("x", "0"), 2)), None) for bits, _ in rows]
    trace = interpreter(work, [cmd[0], "Cold.xdl", "--lib", *cmd[1:]], case.outputs, pins)
    lost = compare(case, rows, trace)
    require(not lost, (case.key, lost))
    return dict(info, events=fingerprint(trace))


def evaluate(work, compiler, orc, case, stage, style, checked, quick):
    source = HERE/stage/style/(case.name+".xdl")
    shutil.copyfile(source, work/source.name)
    cmd = [compiler, source.name, *roots(compiler, checked)]
    result = dict(source=digest(source), changes=edits(source), ir=inspect(work, cmd, case, checked))
    rows = [(bits, case.expect(bits)) for bits in case.inputs_text()]
    result.update(software(work, cmd, orc, case, rows, stage == "first"))
    require(digest(work/source.name) == result["source"], "source changed")
    if not quick:
        for fmt, mode in (("sv", "-g2012"), ("v", "-g2005")):
            name = "dut."+fmt
            (work/name).write_text(call(work, *cmd, "--emit", fmt))
            call(work, "iverilog", mode, "-tnull", "-s", case.name, name)
        result["hardware"] = hardware(work, cmd, case, rows)
        # hardware() leaves the last format's mapped netlist in cells.json.
        require(next(reversed(result["hardware"])) == "gates", "unexpected replay order")
        cells = json.loads((work/"cells.json").read_bytes())["modules"][case.name]["cells"]
        counts = Counter(c["type"] for c in cells.values() if c["type"] != "$scopeinfo")
        require(counts.total() == result["hardware"]["gates"]["cost"]["combinational"], counts)
        result["gate_types"] = counts
        for fmt, hw in result["hardware"].items():
            for phase in ("pre", "post"):
                require(hw[phase] == dict(trace=result["events"], lost={}),
                        (case.key, fmt, phase, hw[phase]))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("compiler", "orc"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--quick", action="store_true", help="skip EDA")
    args = parser.parse_args()
    compiler, orc = (p.resolve(strict=True) for p in (args.compiler, args.orc))
    frozen = json.loads(gzip.decompress((LIBRARY/"dual/results.json.gz").read_bytes()))
    report = dict(identity=identify(compiler, orc), task=digest(HERE/"TASK.md"), cases={})
    require(report["identity"] == frozen["identity"], "wrong kit")
    if not args.quick:
        report["tools"] = tools()
    with TemporaryDirectory() as tmp:
        library = Path(tmp)
        shutil.copytree(LIBRARY/"checked", library/"checked")
        shutil.copyfile(LIBRARY/"dual/IndexValid.xdl", library/"checked/IndexValid.xdl")
        report["library"] = files(library)
        require(report["library"] == frozen["library"], "wrong candidate")
        for stage, cases in STAGES.items():
            for name, style in ORDER:
                case, = [item for item in cases if item.name == name]
                with TemporaryDirectory() as job:
                    key = "/".join((stage, name, style))
                    report["cases"][key] = evaluate(Path(job), compiler, orc, case, stage, style,
                                                    library if style == "library" else None, args.quick)
        require(files(library) == frozen["library"] and report["identity"] == identify(compiler, orc),
                "candidate changed")
    print(json.dumps(report, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
