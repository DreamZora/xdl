"""Force only the raw reset low; leave every flop, including release stages, free."""

import argparse
from functools import cache
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...stage7d.measure import digest, version
from ...syntax.verify_rtl import run, yosys_read
from .runner import FILES, RTL, TOP, project


def disabled(module, gate_level, expected):
    reset, = module["ports"]["rst_n"]["bits"]
    drivers, enables = {}, []
    for cell in module["cells"].values():
        pins, kind = cell["connections"], cell["type"]
        if kind == ("$_DFFE_PP_" if gate_level else "$mem_v2"):
            enables.extend(pins["E" if gate_level else "WR_EN"])
        if kind not in ("$and", "$or", "$logic_and", "$mux", "$_AND_", "$_OR_", "$_MUX_"):
            continue
        if kind == "$logic_and" and (len(pins["A"]) != 1 or len(pins["B"]) != 1):
            continue
        for i, bit in enumerate(pins["Y"]):
            if bit in drivers:
                raise ValueError(f"multiple drivers for bit {bit}")
            drivers[bit] = kind, pins, i
    if len(enables) != expected:
        raise ValueError(f"expected {expected} write enables, got {len(enables)}")

    @cache
    def zero(bit, asserted):
        if bit == reset:
            return asserted
        if bit not in drivers:
            return bit == "0"
        kind, pins, index = drivers[bit]
        a, b = pins["A"][index], pins["B"][index]
        if "and" in kind.lower():
            return zero(a, asserted) or zero(b, asserted)
        if "mux" in kind.lower() and zero(pins["S"][0], asserted):
            return zero(a, asserted)
        # Either input can reach the output of an unknown-select mux.
        return zero(a, asserted) and zero(b, asserted)

    for i, bit in enumerate(enables):
        if not zero(bit, True) or zero(bit, False):
            raise ValueError(f"write enable {i}: raw rst_n did not independently suppress writing")
    return len(enables)


def audit(modules, target):
    for parent, child in ((TOP, "machine"), ("DmaSoc", "shared")):
        unit = modules[parent]
        if unit["cells"][child]["connections"]["rst_n"] != unit["ports"]["rst_n"]["bits"]:
            raise ValueError(f"wrong reset on {parent}.{child}")
    gates = target == "gates"
    return dict(fifo=disabled(modules[TOP], gates, 32 if gates else 8),
                ram=disabled(modules["SharedRam"], gates, 8192 if gates else 32))


def verify(compiler):
    with TemporaryDirectory(prefix="r8-guards-") as tmp:
        work = Path(tmp)
        info = project(work, compiler)
        report = {}
        for target, file in FILES.items():
            load = yosys_read(target, "input") if target in RTL else f"read_rtlil {file}"
            extra = "proc; memory_share; memory_collect;" if target in RTL else ""
            run(work, "yosys", "-q", "-p", f"{load}; hierarchy -check -top {TOP}; {extra} "
                "check -assert; write_json raw.json", timeout=180)
            report[target] = audit(json.loads((work/"raw.json").read_bytes())["modules"], target)
            report[target]["sha256"] = info["exports"][target]["sha256"]
        return dict(compiler=digest(compiler), yosys=version("yosys", "-V"), targets=report)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    if args.json and args.json.resolve() == compiler:
        cli.error("choose a separate report file")
    report = verify(compiler)
    print(report["targets"])
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
