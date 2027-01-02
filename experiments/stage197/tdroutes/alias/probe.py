"""Isolate generation of the seven user netlists from their TD results."""
from argparse import ArgumentParser
import os
from pathlib import Path

from ....evidence_output import save_report
from ...td.reports import require
from ...tdclock.mesh import inspector
from ...tdpins.compare import run


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--archive", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--vendor", type=Path)
    args = cli.parse_args()
    os.umask(0o077)
    args.out = args.out.resolve()
    args.out.mkdir()
    reference = (args.archive/"tdroutes/clk-full-id-2/yadan_blink/td").resolve(strict=True)
    command = [*inspector(), "--ro-bind", reference/"check.pnl", "/divider.pnl",
               "--ro-bind", Path(__file__).with_name("spellings.py").resolve(), "/spellings.py"]
    if args.vendor is None:
        adc = (args.archive/"td/20270101-066b90fb/yadan_blink/default-1/inputs/top.adc").resolve(strict=True)
        (args.out/"inputs").mkdir()
        command += ["--bind", args.out/"inputs", "/private", "--ro-bind", adc, "/pins.adc"]
    else:
        command += ["--ro-bind", args.vendor.resolve(strict=True), "/vendor",
                    "--ro-bind", reference/"design.bit", "/original.bit"]
    command += ["/usr/bin/python3", "-SB", "/spellings.py", "read" if args.vendor else "inputs"]
    result = run(command, args.out/"check.log")
    save_report(args.out/"report.json", result.stdout)
    require(result.returncode == 0, "controlled spellings")


if __name__ == "__main__":
    main()
