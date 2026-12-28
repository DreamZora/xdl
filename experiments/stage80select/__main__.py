"""Replay round 1 on an authenticated RC2 kit plus the matching optional ORC."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..stage13.hardware import logic
from ..stage78lang.replay import bench, call, digest, fingerprint, interpreter, require
from ..stage80extend import FORMATS
from . import CASES, HERE, Case, compare, unpack
from .faults import SOURCES, mutate, negatives
from .guard import replace_valid
from .checked import roots, source as read_source, verify_units


def identify(compiler, orc):
    receipt = json.loads((HERE.parent/"stage83build/rc2/results.json").read_bytes())["builds"][0]
    kit = compiler.parent
    require(digest(compiler) == receipt["programs"]["static"] and digest(orc) == receipt["programs"]["orc"]
            and digest(kit/"release.json") == receipt["release"], "wrong RC2 binaries or kit")
    release = json.loads((kit/"release.json").read_bytes())
    libs = {path: sha for path, sha in release["sha256"].items() if path.startswith("stdlib/")}
    require(libs and all(digest(kit/path) == sha for path, sha in libs.items()), "kit library drift")
    return dict(revision=release["commit"], compiler=digest(compiler), orc=digest(orc),
                libraries=fingerprint(libs))


def hardware(work, cmd, case, rows):
    (work/"rows.txt").write_text("".join(bits+"\n" for bits, _ in rows))
    (work/"bench.v").write_text(bench(case.inputs, case.outputs, case.name, len(rows)))
    result = {}
    for fmt, read in FORMATS.items():
        source = "dut."+fmt
        (work/source).write_text(call(work, *cmd, "--emit", fmt))
        call(work, "yosys", "-q", "-p",
             f"{read} {source}; hierarchy -check -top {case.name}; proc; check -assert; "
             "write_verilog -noattr raw.v; synth -flatten -noabc; check -assert; scc -expect 0; "
             "write_json cells.json; write_verilog -noattr mapped.v")
        cost = logic(json.loads((work/"cells.json").read_bytes())["modules"][case.name])
        require(not cost["flops"], cost)
        result[fmt] = dict(cost=cost)
        for phase, rtl in [("pre", source if fmt in ("sv", "v") else "raw.v"), ("post", "mapped.v")]:
            flag = "-g2012" if rtl.endswith(".sv") else "-g2005"
            call(work, "iverilog", flag, "-s", "bench", "-o", "sim", rtl, "bench.v")
            trace = [dict(zip(case.outputs, line.split(), strict=True))
                     for line in call(work, "vvp", "sim").splitlines()]
            result[fmt][phase] = dict(trace=fingerprint(trace), lost=compare(case, rows, trace))
    return result


def component(work, compiler, orc, case, guard=False, *, checked=None, coding="std.coding", members=None):
    require(not guard or (not checked and coding == "std.coding"), "incompatible wrapper variants")
    source = SOURCES[case.name]
    text = replace_valid(source, case) if guard else read_source(source, checked, coding)
    (work/source.name).write_text(text)
    args = roots(compiler, checked)
    for key, value in case.params.items():
        args.extend(["-P", f"{key}={value}"])
    cmd = [compiler, source.name, *args]
    sig = json.loads(call(work, *cmd, "--emit", "signature"))
    require(not sig["domains"] and not sig["latch"], sig)
    for side, pins in (("inputs", case.inputs), ("outputs", case.outputs)):
        require({k: p["width"] for k, p in sig[side].items()} == pins, sig)
        for key, width in pins.items():
            require(sig[side][key]["type"] == ("bit" if key == "valid" else f"uint[{width}]"), sig)
    units = json.loads(call(work, *cmd, "--emit", "ir"))["definitions"]
    child = units[case.name]["instances"]["pick"]["definition"]
    verify_units(units, units[child], case, compiler, checked, coding, members)
    widest = max(node["width"] for unit in units.values() for node in unit["nodes"])
    rows = [(bits, case.expect(bits)) for bits in case.inputs_text()]
    known = [(unpack(case.inputs, bits), unpack(case.outputs, want))
             for bits, want in rows if "x" not in bits]
    path = work/"known.jsonl"
    path.write_text("".join(json.dumps(dict(inputs=p, expect=q))+"\n" for p, q in known))
    result = dict(rows=len(rows), known=len(known), vectors=fingerprint(rows), max_node_width=widest,
                  invalid=sum(not want["valid"] for _, want in known), source=digest(work/source.name))
    for engine, exe in (("interpreter", compiler), ("orc", orc)):
        reject = engine == "orc" and case.n == 16 and case.w in (8, 65)
        out = call(work, exe, *cmd[1:], "--sim", path.name, "--engine", engine, fails=reject)
        if reject:
            width = 136 if case.w == 8 else 1040
            require(widest > 128 and f"E_TARGET: LLVM ORC supports values up to 128 bits, got {width} bits"
                    in out, out)
            result[engine] = f"E_TARGET/{width}"
            continue
        records = [json.loads(line) for line in out.splitlines()]
        require(records.pop() == dict(status="ok", samples=len(known), checked=len(known), engine=engine),
                engine)
        for i, (record, (_, want)) in enumerate(zip(records, known, strict=True), 1):
            require(record == dict(sample=i, before=None, after=want), (record, want))
        result[engine] = "checked"

    if case.w == 65:
        return result
    cold = HERE/("Cold"+source.name)
    if guard or checked or coding != "std.coding":
        text = replace_valid(cold, case, cold=True) if guard else read_source(cold, checked, coding)
        (work/cold.name).write_text(text)
        cold = work/cold.name
    pins = [(dict(clk=0, rst=0, mask=int("".join("1" if b == "x" else "0" for b in bits), 2),
                  payload=int(bits.replace("x", "0"), 2)), None) for bits, _ in rows]
    trace = interpreter(work, [compiler, cold, *args], case.outputs, pins)
    result["events"] = dict(trace=fingerprint(trace), lost=compare(case, rows, trace), source=digest(cold))
    result["hardware"] = hardware(work, cmd, case, rows)
    return result


def faults(report, compiler, orc, checked=None, *, coding="std.coding"):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        report["errors"] = negatives(work, compiler, checked, coding)
        report["faults"] = {
            case.name+"/"+label: mutate(work, compiler, orc, case, label == "reverse", checked, coding)
            for case in (Case(3, 2), Case(3)) for label in ("reverse", "invalid")
        }


def tools():
    versions = {}
    for tool in ("yosys", "iverilog", "vvp"):
        info = subprocess.run([tool, "-V"], check=True, capture_output=True, text=True, timeout=10)
        versions[tool] = (info.stdout+info.stderr).splitlines()[0]
    return versions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("compiler", "orc"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--guard", action="store_true", help="specialize the wrapper's valid check")
    args = parser.parse_args()
    compiler, orc = (path.resolve(strict=True) for path in (args.compiler, args.orc))
    report = dict(identity=identify(compiler, orc), cases={})
    if args.guard:
        baseline = json.loads((HERE/"results.json").read_bytes())
        require(baseline["identity"] == report["identity"], "different RC2")
        report["baseline"] = digest(HERE/"results.json")
    else:
        faults(report, compiler, orc)
    report["tools"] = tools()
    for case in CASES:
        with TemporaryDirectory() as tmp:
            if args.guard and case.w == 65:
                continue
            row = component(Path(tmp), compiler, orc, case, args.guard)
            if args.guard:
                require(row["vectors"] == baseline["cases"][case.key]["vectors"], case.key)
                require(not row["events"]["lost"], (case.key, row["events"]))
                for fmt, data in row["hardware"].items():
                    for phase in ("pre", "post"):
                        require(data[phase]["trace"] == row["events"]["trace"], (case.key, fmt, phase))
            report["cases"][case.key] = row
    require(report["identity"] == identify(compiler, orc), "program changed")
    print(json.dumps(report, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
