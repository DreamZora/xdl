"""Collect independent EG4 distributed memory controls under the normal TD isolation."""
from argparse import ArgumentParser
import os
from pathlib import Path

from ..tdhalves.__main__ import build
from .fixtures import CHECKS, LABELS, PADS, tables

HERE = Path(__file__).resolve().parent


def main():
    cli = ArgumentParser(description=__doc__)
    for field in ("td-root", "license-dir", "out"):
        cli.add_argument("--"+field, required=True, type=Path)
    runs = {"first": ("first",), "labels": LABELS, "checks": CHECKS}
    cli.add_argument("--group", choices=runs, required=True)
    args = cli.parse_args()
    if any(args.out.resolve().is_relative_to(p.resolve()) for p in (args.td_root, args.license_dir)):
        cli.error("separate outputs required")
    os.umask(0o077)
    args.out.mkdir()
    adc = "".join(f"set_pin_assignment {{{pin}}} {{LOCATION=P{pad}; IOSTANDARD=LVCMOS33;}}\n"
                  for pin, pad in PADS.items() if pin not in "abcdy")
    for case in runs[args.group]:
        macros = "".join(f"`define D{i} 16'h{word:04X}\n" for i, word in enumerate(tables(case)))
        rtl = macros + (HERE/"sample.v").read_text()
        if build(args, args.out/case, rtl, adc, False):
            return 1


if __name__ == "__main__":
    raise SystemExit(main())
