"""Run one optional tool from a trusted XDL checkout."""
import argparse
import runpy
import sys

COMMANDS = {
    "extensions": "inspect explicit local extension directories or run a selected tool",
    "bind": "bind checked leaf implementations from explicit extension packages",
    "project": "resolve a manifest, check locks and build units",
    "catalog": "list, inspect or select explicit XDL source libraries",
    "editor": "format XDL or run the stdio language server",
    "trace": "trace possible sources of an observed mismatch",
    "expand": "expand bounded loops and recover source coordinates",
    "records": "pack fields or check and connect instance ports",
    "enums": "generate decoders with explicit invalid-code handling",
    "contracts": "check holds, deliveries and cancellations in event traces",
    "wiring": "check connections or generate named field layouts",
    "topology": "recover template coordinates for generated lines",
    "ranges": "check a bounded expression domain against IR",
    "resources": "report source or synthesized resources",
    "timing": "export constraints or check mapped static timing",
    "vendor": "install pinned source libraries from cached Git snapshots",
    "assist": "query signals and replay edits against an observed failure",
    "verify": "check assertions or equivalence with Yosys SAT",
    "mapping": "select an explicit synthesis target and check mapped resources",
    "coverage": "verify model and timing coverage against a target contract",
    "iceio": "replay a trusted iCE40 netlist with an explicit Icarus dialect",
    "iceproduct": "place and check a registered UP5K multiplier against the selected timing table",
    "clockpaths": "check selected mapped clock crossings with OpenSTA",
    "process": "rerun a trusted local tool record",
}


def main():
    parser = argparse.ArgumentParser(
        prog="python3 -m xdl_tools", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="\n".join(f"  {k:12}{v}" for k, v in COMMANDS.items()))
    parser.add_argument("tool", metavar="TOOL", choices=COMMANDS)
    tool = parser.parse_args(sys.argv[1:2]).tool
    del sys.argv[1]
    runpy.run_module(f"xdl_tools.{tool}", run_name="__main__", alter_sys=True)


if __name__ == "__main__":
    main()
