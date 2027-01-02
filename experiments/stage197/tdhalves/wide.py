"""Use TD's ordinary LUT synthesis to check wide primitive controls."""
from argparse import ArgumentParser
import os
from pathlib import Path

SIX = "62D983B2A6C50962"
SEVEN = "C2713F65F0A7DC10" + SIX
TABLES = {6:SIX, 7:SEVEN}


def behavioral(n, table):
    bits = 1 << n
    ports = "abcdefg"[:n]
    return ("module truth_probe(input "+", ".join(ports)+", output y);\n"
            + f"    wire [{bits-1}:0] lookup = {bits}'h{table};\n"
            + "    assign y = lookup[{"+",".join(reversed(ports))+"}];\nendmodule\n")


def main():
    from .__main__ import build
    from .fixtures import edits
    cli = ArgumentParser(description=__doc__)
    for name in ("td-root", "license-dir", "out"):
        cli.add_argument("--"+name, type=Path, required=True)
    cli.add_argument("--group", choices=("behavior", "physical"), required=True)
    args = cli.parse_args()
    if any(args.out.resolve().is_relative_to(p.resolve()) for p in (args.td_root, args.license_dir)):
        cli.error("keep results outside TD")
    os.umask(0o077)
    args.out.mkdir()
    for n, table in TABLES.items():
        adc = "".join(f"set_pin_assignment {{{pin}}} {{LOCATION=P{index}; IOSTANDARD=LVCMOS33;}}\n"
                      for index,pin in enumerate("efg"[:n-4],11))
        if args.group == "physical":
            for name, z in ([("z2",2), ("z3",3)] if n == 6 else [("pair",2)]):
                loc = f"set_inst_assignment {{left}} {{location = x3y54z{z};}}\n"
                if n == 7:
                    loc += "set_inst_assignment {right} {location = x3y54z3;}\n"
                    loc += "set_inst_assignment {pick} {location = x3y54z0;}\n"
                for case, mask in edits(n).items():
                    dev = "`define PAIR\n" if n == 7 else ""
                    for i in range(1 << (n-4)):
                        dev += f"`define {'LH'[i//4]}{i%4} 16'h{mask >> (16*i) & 65535:04x}\n"
                    dev += Path(__file__).with_name("wide.v").read_text()
                    if build(args, args.out/name/case, dev, adc + loc, True):
                        return 1
            continue
        half = len(table)//2
        for name, value in (("first",table), ("swapped",table[half:]+table[:half])):
            if build(args, args.out/f"lut{n}"/name, behavioral(n,value), adc, True):
                return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
