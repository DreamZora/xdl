"""Isolate differences in synthesized MCU register counts with Yosys -nofsm."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..interrupts.generate import project
from ..mcu.replay import command
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest, version
from ..syntax.verify_rtl import run
from .system_netlist import RTL, TARGETS, read_design

PHASE = {"bridge.phase": 2, "soc.core.cpu.phase": 3}


def counts(mod):
    outputs = [q for cell in mod["cells"].values() if "DFF" in cell["type"]
               for q in cell["connections"]["Q"]]
    seen = set(outputs)
    if len(seen) != len(outputs):
        raise ValueError("duplicate register outputs")
    widths = {}
    for name in PHASE:
        bits = mod["netnames"][name]["bits"]
        if not seen.issuperset(bits) or len(set(bits)) != len(bits):
            raise ValueError(f"{name}: missing or shared state bit")
        seen.difference_update(bits)
        widths[name] = len(bits)
    return dict(phase=widths, flip_flops=len(outputs), other=len(seen), cells=len(mod["cells"]))


def measure(folder, compiler, name):
    project(folder, name)
    command_line = [compiler, *command(folder, "Mcu")]
    results = {}
    for target in TARGETS:
        filename = folder / ("input." + (target if target in RTL else "il"))
        filename.write_text(success(invoke(folder, command_line, "--emit", target)))
        # Use separate processes with the exact readback sequence of the replay.
        # A design -save/load roundtrip can change combinational optimization order.
        sample = dict(sha256=digest(filename))
        for tag, extra in (("normal", ""), ("nofsm", " -nofsm")):
            run(folder, "yosys", "-q", "-p",
                f"{read_design(target)}; synth -top Mcu -flatten -noabc{extra}; "
                f"check -assert; scc -expect 0; write_json {tag}.json", timeout=120)
            sample[tag] = counts(json.loads((folder / f"{tag}.json").read_text())["modules"]["Mcu"])
        if sample["nofsm"]["phase"] != PHASE:
            raise ValueError(f"{name} {target}: unexpected original state width")
        results[target] = sample
    others = {s[tag]["other"] for s in results.values() for tag in ("normal", "nofsm")}
    if len(others) != 1:
        raise ValueError(f"{name}: residual difference outside the two FSMs")
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--json", type=Path, required=True)
    args = parser.parse_args()
    binary = args.compiler.resolve(strict=True)
    if args.json.resolve() == binary:
        parser.error("use a separate report path")
    report = dict(compiler=digest(binary), yosys=version("yosys", "-V"), builds={})
    for name in ("irq", "moved"):
        with TemporaryDirectory() as tmp:
            block = report["builds"][name] = measure(Path(tmp), binary, name)
            print(name, {k: (v["normal"]["flip_flops"], v["nofsm"]["flip_flops"])
                         for k, v in block.items()}, flush=True)
    if report["compiler"] != digest(binary):
        raise ValueError("compiler changed during analysis")
    args.json.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
