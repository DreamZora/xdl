"""Run directed N5 coverage, including propagated unknowns and source mutations."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...n4a.hardware.pack import compact
from ...stage5.runner import edit
from ...stage7a.runner import invoke, success
from ...stage7d.measure import digest, version
from ...stage8b.hardware import audit, runner
from ...stage8b.simulation.runner import events
from ...stage8b.simulation.trace import samples
from ...syntax.verify_rtl import run, write_dut, yosys_read
from . import oracle


def boundary(work, binary, orc, case, rows):
    (work / "samples.jsonl").write_text(samples(rows))
    response = {}
    for engine, exe in (("interpreter", binary), ("orc", orc)):
        result = invoke(work, [exe, case.top + ".xdl"], "--sim", "samples.jsonl", "--engine", engine)
        if case.width:
            expected = ("E_TARGET: LLVM ORC does not support memory words" if engine == "orc"
                        else "E_UNINITIALIZED: sample 1: first edge requires rst=1")
        else:
            expected = "requires combinational logic or one edge with synchronous reset"
        if result.returncode != 1 or result.stdout or expected not in result.stderr:
            raise ValueError(f"{case.top}/{engine}: {expected} missing in {result.stderr}")
        response[engine] = result.stderr.strip()
    return response


def synth_cursor(work, case, target, code):
    if target in ("sv", "v"):
        write_dut(work, code, target)
        setup, original = yosys_read(target) + "; proc", "dut." + target
    else:
        (work / "dut.il").write_text(code)
        setup, original = "read_rtlil dut.il", "raw.v"
    run(work, "yosys", "-q", "-p",
        f"{setup}; hierarchy -check -top {case.top}; check -assert; write_json raw.json; "
        f"write_verilog -noattr raw.v; synth -top {case.top} -flatten -noabc; check -assert; "
        "scc -expect 0; write_json mapped.json; write_verilog -noattr mapped.v")
    if original == "raw.v":
        run(work, "iverilog", "-g2001", "-tnull", "raw.v", timeout=300)
    run(work, "iverilog", "-g2001", "-tnull", "mapped.v", timeout=300)
    raw, mapped = [audit.module_for(case, json.loads((work / (k + ".json")).read_text())["modules"])
                   for k in ("raw", "mapped")]
    cells = raw["cells"].values()
    if audit.flops(cells) != 28:
        raise ValueError("expected two 14-bit state words")
    return original, dict(raw_cells=Counter(c["type"] for c in cells), mapped=audit.mapped(mapped))


def synth_memory(work, case, target, code):
    if target in ("v", "sv"):
        write_dut(work, code, target)
        read = yosys_read(target) + "; proc"
        inspect = "opt; memory_share; memory_collect; opt_clean; check -assert; write_json raw.json"
        original = f"dut.{target}"
    else:
        (work / "dut.il").write_text(code)
        read = "read_rtlil dut.il"
        inspect = "write_json raw.json; write_verilog -noattr raw.v"
        original = "raw.v"
    run(work, "yosys", "-q", "-p",
        f"{read}; hierarchy -check -top {case.top}; check -assert; design -save source; "
        f"{inspect}; design -load source; synth -top {case.top} -flatten -noabc; "
        "check -assert; scc -expect 0; select -assert-none t:$mem*; write_json mapped.json",
        timeout=360)
    raw, mapped = [audit.module_for(case, json.loads((work / (k + ".json")).read_text())["modules"])
                   for k in ("raw", "mapped")]
    stats = dict(raw_cells=Counter(c["type"] for c in raw["cells"].values()),
                 mapped=audit.mapped(mapped))
    if target in ("v", "sv"):
        audit.shape(case, raw)
    else:
        audit.direct(case, target, raw)
        if target == "gates":
            stats["raw_pack"] = compact(work, case.top, work / "raw.json")
            (work/"compact.v").replace(work/"raw.v")
        run(work, "iverilog", "-g2001", "-tnull", "raw.v", timeout=300)
    stats["mapped_pack"] = compact(work, case.top, work / "mapped.json")
    (work/"compact.v").replace(work/"mapped.v")
    run(work, "iverilog", "-g2001", "-tnull", "mapped.v", timeout=300)
    return original, stats


def replay(work, case, rows, original, key):
    pins, _ = case.ports
    (work/"inputs.bin").write_text("".join(runner.packed(pins, r["inputs"]) + "\n" for r in rows))
    (work/"tb.sv").write_text(runner.bench(case, len(rows)))
    for design in (original, "mapped.v"):
        run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", design, "tb.sv", timeout=300)
        actual = runner.compare(case, rows, run(work, "vvp", "sim", timeout=300))
        if actual != key:
            raise ValueError(f"{case.top}/{design}: expected {key} but got {actual}")


def hardware(binary, case, source, rows, key, target):
    with TemporaryDirectory(dir=oracle.TMP) as tmp:
        work = Path(tmp)
        src = case.top + ".xdl"
        (work/src).write_text(source)
        code = success(invoke(work, [binary, src], "--emit", target, timeout=90))
        synth = synth_memory if case.width else synth_cursor
        original, stats = synth(work, case, target, code)
        replay(work, case, rows, original, key)
        return dict(sha256=sha256(code.encode()).hexdigest(), bytes=len(code.encode()), **stats)


def suite(binary, orc, pool, quick):
    report, jobs = {}, {}
    for case in oracle.CASES:
        rows = list(oracle.memory(case) if case.width else oracle.cursor())
        widths = case.ports[1]
        for label, mutation in {"normal": None, **oracle.mutations(case)}.items():
            name = case.top + "/" + label
            source, key = case.source, None
            if mutation:
                old, new, (i, phase, pin, want, got) = mutation
                source = edit(source, old, new)
                key = (i, phase, pin, f"{want:0{widths[pin]}b}", f"{got:0{widths[pin]}b}")
            record = report[name] = dict(samples=len(rows), first_difference=key, hardware={},
                                         source=sha256(source.encode()).hexdigest(),
                                         vectors=sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest())
            with TemporaryDirectory(dir=oracle.TMP) as tmp:
                work = Path(tmp)
                src = case.top + ".xdl"
                (work / src).write_text(source)
                result = events(work, [binary, src], rows, widths, expected=key)
                record["trace"] = sha256(result.encode()).hexdigest()
                if not mutation:
                    record["implicit_rejections"] = boundary(work, binary, orc, case, rows)
            if not quick:
                for target in reversed(runner.TARGETS):
                    jobs[name, target] = pool.submit(hardware, binary, case, source, rows, key, target)
            print(name, len(rows), "events passed", flush=True)
    names = {f: k for k, f in jobs.items()}
    failures = []
    for future in as_completed(names):
        name, target = names[future]
        if future.exception():
            print(name, target, future.exception(), flush=True)
            failures.append(future.exception())
            continue
        report[name]["hardware"][target] = future.result()
        print(name, target, "raw and mapped passed", flush=True)
    if failures:
        raise failures[0]
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--compiler", type=Path, default=Path("target/n4a-tools/xumi"))
    p.add_argument("--orc", type=Path, default=Path("target/n4a-tools/orc/release/xumi"))
    p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--quick", action="store_true")
    p.add_argument("--json", type=Path)
    args = p.parse_args()
    binary, orc = [path.resolve(strict=True) for path in (args.compiler, args.orc)]
    if args.json and args.json.resolve() in (binary, orc):
        p.error("report would overwrite a binary")
    oracle.TMP.mkdir(parents=True, exist_ok=True)
    stamps = dict(compiler=digest(binary), orc=digest(orc))
    tools = dict(xumi=version(binary, "--version"))
    if not args.quick:
        tools.update(yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"))
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        designs = suite(binary, orc, pool, args.quick)
    if stamps != dict(compiler=digest(binary), orc=digest(orc)):
        raise ValueError("compiler changed")
    if args.json:
        report = dict(quick=args.quick, tools=tools, binaries=stamps, designs=designs)
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
