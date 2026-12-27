"""Exercise generated XDL against the original independent oracles."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from xdl_tools.topology import Layout, RuntimeIndex, pack

from ..baselines.runner import execute, interface
from ..round1.generate.__main__ import check_chain
from ..round1.indices import probe
from ..stage7d.measure import digest, version
from .allocator import allocation
from .interrupts import irq, walk


def columns(work, binary, quick):
    work.mkdir()
    path = work / "Column.xdl"
    spec = SimpleNamespace(SOURCES=(path,), GRAPH={"Column": {}}, FAULTS=probe.faults(),
                           INPUTS=dict(rst=1, data=30, sel=2), OUTPUTS=dict(q=10))
    layout = Layout((3, 3), 5)
    lanes = [pack(layout.at("data", row, col) for row in (0, 1)) for col in range(3)]
    result = {}
    for mode, expr in (("static", lanes[0]), ("dynamic", RuntimeIndex("sel", 2).select(lanes, default="0"))):
        if expr != probe.column(mode):
            raise ValueError(f"column {mode} differs from the original expression")
        path.write_text(probe.source(mode))
        case = interface(spec, list(probe.vectors(mode)))
        result[mode] = execute(spec, case, {"interpreter": binary}, quick)
        if mode == "dynamic":
            for name in spec.FAULTS:
                result[name] = execute(spec, case, {"interpreter": binary}, quick, name)
    return result


def run(binary, quick):
    report = dict(compiler=digest(binary), hardware=not quick, tools=[version(binary, "--version")])
    if not quick:
        report["tools"].extend(version(tool, "-V") for tool in ("yosys", "iverilog", "vvp"))
    with TemporaryDirectory(prefix="xdl-topology-") as tmp:
        work = Path(tmp)
        report["allocator"] = allocation(work / "allocation", binary, quick)
        report["irq"] = {str(n): irq(work / f"irq{n}", binary, n, quick) for n in (1, 3)}
        report["columns"] = columns(work / "columns", binary, quick)
        report["original_chain"] = check_chain(work, binary, None, quick)
        if not quick:
            report["walk"] = walk(work / "walk", binary)
    if digest(binary) != report["compiler"]:
        raise ValueError("compiler changed during replay")
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xdl"))
    cli.add_argument("--quick", action="store_true", help="skip hardware replays and large IRQ walk")
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    binary = args.compiler.resolve(strict=True)
    if args.json and args.json.resolve() == binary:
        cli.error("choose an output separate from the compiler")
    result = run(binary, args.quick)
    if args.json:
        args.json.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(f"Allocator {result['allocator']['samples']} cycles, "
          f"IRQ {sum(v['samples'] for v in result['irq'].values())} cycles, "
          f"columns and original chain passed. Hardware and walk {'skipped' if args.quick else 'passed'}.")


if __name__ == "__main__":
    main()
