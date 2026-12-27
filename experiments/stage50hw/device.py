"""Dual-signedness, four-output UltraPlus inference and exhaustive cell replay."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from itertools import product
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from .baseline import HERE
from ..rtl_map.audit import require
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest, version
from ..stage8a.tracking import DIRECT, FORMATS
from ..stage46h.device import HERE as REF, measure, plans, vectors
from ..syntax.verify_rtl import ROOT, run, write_dut, yosys_read

SOURCE = """module Mul8(in a: uint[8], in b: uint[8], out product: uint[16]) {{
    drive product = {op}(a, b)
}}
"""


def raw_shape(module, fmt, signed):
    cells = [c for c in module["cells"].values() if c["type"] == "$mul"]
    if fmt == "gates":
        require(not cells, "unexpected gate-level multiplier cell")
        return {}
    require(len(cells) == 1, f"{fmt}: expected a single multiplier")
    mult, = cells
    shape = {k: int(v, 2) for k, v in mult["parameters"].items()}
    ports, wires = module["ports"], mult["connections"]
    require(shape["Y_WIDTH"] == 16 and wires["Y"] == ports["product"]["bits"],
            "truncated or remapped product")
    for k in ("A", "B"):
        bits = ports[k.lower()]["bits"]
        width = shape[k + "_WIDTH"]
        require(len(bits) == 8 and width in (8, 16), f"bad width {shape}")
        extension = bits[-1] if signed else "0"
        require(wires[k] == bits + [extension]*(width-8), f"unexpected extension {shape}")
        if width == 8 or fmt == "rtlil":
            require(shape[k + "_SIGNED"] == int(signed), f"wrong signedness {shape}")
    return shape


def candidate(exe, model, fmt, signed, dsp):
    with TemporaryDirectory(prefix="xdl-50-u-") as tmp:
        work = Path(tmp)
        op = "smul" if signed else "umul"
        (work/"Mul8.xdl").write_text(SOURCE.format(op=op))
        source = success(invoke(work, [exe, "Mul8.xdl"], "--emit", fmt))
        if fmt in DIRECT:
            (work/"dut.il").write_text(source)
            read, path = "read_rtlil dut.il", work/"dut.il"
        else:
            write_dut(work, source, fmt)
            read, path = yosys_read(fmt), work/f"dut.{fmt}"
        setup = f"{read}; hierarchy -check -top Mul8; proc; check -assert; "
        run(work, "yosys", "-q", "-p", setup+"write_json raw.json")
        shape = raw_shape(json.loads((work/"raw.json").read_bytes())["modules"]["Mul8"], fmt, signed)
        option = "-dsp" if dsp else ""
        run(work, "yosys", "-q", "-p", setup+
            f"synth_ice40 -device u -top Mul8 {option}; check -assert; scc -expect 0; "
            "write_json mapped.json; write_verilog -noattr mapped.v")
        mapped = json.loads((work/"mapped.json").read_bytes())["modules"]["Mul8"]["cells"]
        cells = Counter(c["type"] for c in mapped.values() if c["type"] != "$scopeinfo")
        require(set(cells) <= {"SB_MAC16", "SB_LUT4", "SB_CARRY"}, f"unexpected primitives {cells}")
        registers = []
        for c in mapped.values():
            if c["type"] == "SB_MAC16":
                registers.extend(int(v, 2) for k, v in c["parameters"].items() if "REG" in k)
        require(not any(registers), "registered multiplier")
        require(dsp or not cells["SB_MAC16"], "DSP in software-only mapping")
        (work/"expected.hex").write_text(vectors(signed))
        run(work, "iverilog", "-g2012", "-s", "bench", "-o", "sim", model, "mapped.v",
            ROOT/REF/"bench.sv")
        require(run(work, "vvp", "sim", timeout=120).strip() == "PASS 65536", "incomplete replay")
        return dict(source=digest(path), expected=digest(work/"expected.hex"), samples=65536,
                    shape=shape, cells=cells, register_flags=len(registers))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--jobs", type=int, default=3, choices=range(1, 9))
    cli.add_argument("--model", type=Path)
    cli.add_argument("--json", type=Path)
    cli.add_argument("--compare", action="store_true")
    cli.add_argument("--optimized", action="store_true", help="compare with the optimized gate archive")
    opts = cli.parse_args()
    if opts.optimized and not opts.compare:
        cli.error("--optimized selects the reference for --compare")
    exe = opts.compiler.resolve(strict=True)
    binaries = {k: Path(shutil.which(k)).resolve(strict=True) for k in ("yosys", "yosys-abc", "iverilog", "vvp")}
    model = (opts.model or binaries["yosys"].parents[1]/"share/yosys/ice40/cells_sim.v").resolve(strict=True)
    files = dict(binaries, xdl=exe, model=model, bench=ROOT/REF/"bench.sv")
    hashes = {k: digest(v) for k, v in files.items()}
    old = json.loads((ROOT/REF/"device.json").read_bytes())
    require(dict(old["hashes"], xdl=hashes["xdl"]) == hashes, "46h tool or model mismatch")

    def verify(plan):
        kind, signed, dsp = plan
        key = "/".join((kind, "signed" if signed else "unsigned", "dsp" if dsp else "soft"))
        if kind in FORMATS:
            row = candidate(exe, model, *plan)
        else:
            row = measure(exe, model, *plan)
            require(old["cases"][key] == row, f"reference mapping changed: {key}")
        print(key, row["cells"], flush=True)
        return key, row

    with ThreadPoolExecutor(max_workers=opts.jobs) as pool:
        sequence = [*plans(), *product(FORMATS, (False, True), (False, True))]
        results = dict(pool.map(verify, sequence))
    require(hashes == {k: digest(v) for k, v in files.items()}, "changed model or compiler")
    report = dict(hashes=hashes, cases=results, yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"))
    if opts.compare:
        reference = "device-optimized.json" if opts.optimized else "device.json"
        saved = json.loads((ROOT/HERE/reference).read_bytes())
        saved["hashes"]["xdl"] = hashes["xdl"]
        require(saved == report, "changed device results")
    if opts.json:
        require(opts.json.resolve() not in set(files.values()), "use a separate report path")
        opts.json.write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")


if __name__ == "__main__":
    main()
