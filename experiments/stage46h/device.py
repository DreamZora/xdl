"""Isolate a single variable product on an UltraPlus synthesis target."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from ..evidence_output import new_report, save_report
from ..mac.oracle import signed
from ..rtl_map.audit import require
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest, version
from ..syntax.verify_rtl import run
from .runner import HERE, IMPORT, MAC, prepare, source as original_source

XUMI = """import std.product as P
module Mul8(in a: uint[8], in b: uint[8], out product: uint[16]) {{
    inst core = P.{component}(a = a, b = b)
    drive product = core.product
}}
"""
VERILOG = """module Mul8(input [7:0] a, input [7:0] b, output [15:0] product);
    assign product = {expr};
endmodule
"""


def vectors(complement):
    numbers = [signed(x) if complement else x for x in range(256)]
    return "".join(f"{a*b % 65536:04x}\n" for a in numbers for b in numbers)


def design(work, exe, kind, complement):
    if kind == "verilog":
        expr = "$signed(a) * $signed(b)" if complement else "a * b"
        return VERILOG.format(expr=expr)
    if kind == "original":
        source = original_source(MAC/"Mul8.xdl").decode()
        extra = []
    else:
        prepare(work, exe, "Products")
        component = "XSignedProduct" if complement else "XUnsignedProduct"
        source = XUMI.format(component=component)
        extra = ["--library", IMPORT]
    (work/"Mul8.xdl").write_text(source)
    return success(invoke(work, [exe, "Mul8.xdl", *extra], "--emit", "v"))


def bench(work):
    path = work/"bench.sv"
    path.write_bytes(original_source(HERE/"bench.sv"))
    return path


def tool_hashes(files):
    hashes = {k: digest(p) for k, p in files.items()}
    hashes["bench"] = sha256(original_source(HERE/"bench.sv")).hexdigest()
    return hashes


def measure(exe, model, kind, complement, dsp):
    with TemporaryDirectory(prefix="xumi-product-ice-") as tmp:
        work = Path(tmp)
        (work/"source.v").write_text(design(work, exe, kind, complement))
        flag = "-dsp" if dsp else ""
        run(work, "yosys", "-q", "-p",
            "read_verilog source.v; hierarchy -check -top Mul8; proc; check -assert; write_json raw.json; "
            f"synth_ice40 -device u -top Mul8 {flag}; check -assert; scc -expect 0; "
            "write_json mapped.json; write_verilog -noattr mapped.v")
        raw = json.loads((work/"raw.json").read_text())["modules"]
        mul = [c for m in raw.values() for c in m["cells"].values() if c["type"] == "$mul"]
        require(len(mul) == int(kind == "verilog"), "wrong input multiplier count")
        shape = {}
        if mul:
            # Yosys sign-extends both signed inputs to the result width during
            # read_verilog. Verify the extension bits, not only the parameters.
            shape = {k: int(v, 2) for k, v in mul[0]["parameters"].items()}
            ports = raw["Mul8"]["ports"]
            inputs = mul[0]["connections"]
            require(shape["Y_WIDTH"] == 16 and inputs["Y"] == ports["product"]["bits"], "wrong product")
            for k in ("A", "B"):
                bits = ports[k.lower()]["bits"]
                width = shape[k+"_WIDTH"]
                require(len(bits) == 8 and width in (8, 16) and shape[k+"_SIGNED"] == int(complement),
                        "wrong operand contract")
                fill = bits[-1] if complement else "0"
                require(inputs[k] == bits + [fill]*(width-8), "wrong extension bits")
        mapped = json.loads((work/"mapped.json").read_text())["modules"]["Mul8"]["cells"]
        cells = Counter(c["type"] for c in mapped.values() if c["type"] != "$scopeinfo")
        require(set(cells) <= {"SB_MAC16", "SB_LUT4", "SB_CARRY"}, f"unexpected cell {cells}")
        for cell in mapped.values():
            if cell["type"] == "SB_MAC16":
                for key, value in cell["parameters"].items():
                    if "REG" in key:
                        require(int(value, 2) == 0, f"registered product: {key}")
        (work/"expected.hex").write_text(vectors(complement))
        run(work, "iverilog", "-g2012", "-s", "bench", "-o", "sim", model, "mapped.v", bench(work))
        trace = run(work, "vvp", "sim", timeout=120)
        require(trace.strip() == "PASS 65536", f"incomplete replay: {trace[:120]}")
        return dict(source=digest(work/"source.v"), expected=digest(work/"expected.hex"),
                    samples=65536, multipliers=len(mul), shape=shape, cells=cells)


def plans():
    for complement in (False, True):
        for kind in ("library", "verilog", "original"):
            if not complement and kind == "original":
                continue
            for dsp in ([True, False] if kind == "verilog" else [True]):
                yield kind, complement, dsp


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--jobs", type=int, default=2, choices=range(1, 8))
    cli.add_argument("--compare", action="store_true")
    cli.add_argument("--model", type=Path)
    cli.add_argument("--json", type=new_report)
    opts = cli.parse_args()
    exe = opts.compiler.resolve(strict=True)
    tools = {k: Path(shutil.which(k)).resolve(strict=True) for k in ("yosys", "yosys-abc", "iverilog", "vvp")}
    model = (opts.model or tools["yosys"].parents[1]/"share/yosys/ice40/cells_sim.v").resolve(strict=True)
    files = dict(tools, xumi=exe, model=model)
    hashes = tool_hashes(files)

    def check(plan):
        kind, signed_mode, dsp = plan
        key = "/".join((kind, "signed" if signed_mode else "unsigned", "dsp" if dsp else "soft"))
        case = measure(exe, model, *plan)
        print(key, case["cells"], flush=True)
        return key, case

    with ThreadPoolExecutor(max_workers=opts.jobs) as pool:
        cases = dict(pool.map(check, plans()))
    require(hashes == tool_hashes(files), "replay inputs changed")
    report = dict(hashes=hashes, cases=cases, yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"))
    text = json.dumps(report, indent=2, sort_keys=True)+"\n"
    if opts.compare:
        require(original_source(HERE/"device.json").decode() == text, "different device report")
    if opts.json:
        save_report(opts.json, text)


if __name__ == "__main__":
    main()
