"""Observe whether a documented FUNC7 choice has a visible remote dependency."""
from argparse import ArgumentParser
import os
from pathlib import Path

from .__main__ import build
from .wide import SEVEN


def control(z, direct):
    template = Path(__file__).with_name("wide.v").read_text()
    macros = ["`define PAIR"]
    bits = int(SEVEN,16)
    for i in range(8):
        word = bits >> (16*i) & 65535
        macros.append(f"`define {'LH'[i//4]}{i%4} 16'h{word:04x}")
    split = template.split("    EG_PHY_MSLICE")[0]
    split = split.replace("output y);", "output y, other);").replace("    wire [1:0] final_word;\n", "")
    before, left, right = split.split("    EG_PHY_LSLICE")
    blocks = [left,right]
    local = blocks[z-2]
    if not direct:
        local = local.replace('.LSFXMUX0("FUNC6"),', '.LSFXMUX0("FUNC6"), .LSFXMUX1("FUNC7"),')
    local = local.replace(".mi({1'b0,f})", ".mi({g,f})")
    blocks[z-2] = local
    outputs = ["low","high"]
    body = before+"".join("    EG_PHY_LSLICE"+b for b in blocks)
    body += f"    assign y = {outputs[z-2]}[{int(not direct)}];\n"
    body += f"    assign other = {outputs[3-z]}[0];\n`endif\nendmodule\n"
    return "\n".join(macros)+"\n"+body


def main():
    cli = ArgumentParser(description=__doc__)
    for name in ("td-root","license-dir","out"):
        cli.add_argument("--"+name, type=Path, required=True)
    cli.add_argument("--remote", action="store_true")
    args = cli.parse_args()
    if any(args.out.resolve().is_relative_to(p.resolve()) for p in (args.td_root, args.license_dir)):
        cli.error("keep results outside TD")
    os.umask(0o077)
    args.out.mkdir()
    adc = "".join(f"set_pin_assignment {{{pin}}} {{LOCATION=P{index}; IOSTANDARD=LVCMOS33;}}\n"
                  for index,pin in enumerate(("e","f","g","other"),11))
    adc += "set_inst_assignment {left} {location = x3y54z2;}\n"
    adc += "set_inst_assignment {right} {location = x3y54z3;}\n"
    if args.remote:
        adc = adc.replace("x3y54","x38y4")
    failed = 0
    for z in (2,3):
        for name in ("cascade","control","same","restore"):
            source = control(z, name=="control")
            if name == "same":
                source = source.replace('"FUNC7"', '"LUTG"')
            failed += int(build(args, args.out/f"z{z}"/name, source, adc, True) != 0)
    return int(failed != 0)


if __name__ == "__main__":
    raise SystemExit(main())
