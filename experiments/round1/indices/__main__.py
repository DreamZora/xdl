"""Run exact-block checks, real engineering workloads and new column probes."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ...axi_lite.replay import simulation
from ...baselines.runner import execute, interface
from ...interconnect.edits import run_sessions, vectors
from ...interrupts import controller
from ...irq_scale import edits, generate, model
from ...rv32.parts import registers
from ...stage7d.measure import digest, version
from ...tiny_tpu.full import test_buffers, test_controller, test_array
from ...tiny_tpu.full.project import project
from ...tiny_tpu.replay import interpret
from . import probe
from .compare import compare


def columns(work, binaries, quick):
    report = {}
    path = work / "Column.xdl"
    spec = SimpleNamespace(SOURCES=(path,), GRAPH={"Column": {}}, FAULTS=probe.faults(),
                           INPUTS=dict(rst=1, data=30, sel=2), OUTPUTS=dict(q=10))
    for mode in ("static", "tree", "dynamic"):
        path.write_text(probe.source(mode))
        case = interface(spec, list(probe.vectors(mode)))
        report[mode] = execute(spec, case, binaries, quick)
        if mode == "dynamic":
            for name in spec.FAULTS:
                report[name] = execute(spec, case, binaries, quick, name)
    if report["tree"]["vectors_sha256"] != report["dynamic"]["vectors_sha256"]:
        raise ValueError("chain and tree must match identical stimuli and expectations")
    return report


def existing(work, binary):
    def check(top, rows, *libs):
        (work / "vectors.jsonl").write_text(vectors(rows))
        command = [binary, f"{top}.xdl"]
        for lib in libs:
            command.extend(("--lib", f"{lib}.xdl"))
        simulation(work, command, "interpreter", rows)
        return len(rows)

    project(work, binary)
    result = {}
    for name, stimuli in (("Input4", test_buffers.input_events),
                          ("Controller4", test_controller.vectors), ("Array4", test_array.vectors)):
        command = [binary, name + ".xdl"]
        if name == "Array4":
            command.extend(("--lib", "Pe.xdl", "--lib", "Mul8.xdl"))
        result[name] = interpret(work, command, list(stimuli()), None)
    (work / "RegFile.xdl").write_text(registers.source())
    rows = [(pins, after, before) for pins, before, after in registers.register_vectors()]
    result["RegFile"] = check("RegFile", rows)
    result["ApbIrq"] = {}
    for count in range(1, 33):
        (work / "ApbIrq.xdl").write_text(controller.source(count))
        result["ApbIrq"][count] = check("ApbIrq", controller.suite(count)[0])
    result["IrqTree"] = {}
    for count in (30, 31, 32):
        generate.materialize(work, count)
        result["IrqTree"][count] = check("IrqTree", model.suite(count, quick=False)[0],
                                         "IrqBank", "IrqCell")
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--orc", type=Path, help="use ORC in addition to the interpreter for Column")
    cli.add_argument("--quick", action="store_true", help="skip hardware and engineering replays")
    args = cli.parse_args()
    binary = args.compiler.resolve(strict=True)
    binaries = {"interpreter": binary}
    if args.orc:
        binaries["orc"] = args.orc.resolve(strict=True)
    report = dict(blocks=compare(), engines={name: digest(v) for name, v in binaries.items()})
    with TemporaryDirectory() as tmp:
        report["columns"] = columns(Path(tmp), binaries, args.quick)
        if not args.quick:
            report["tools"] = [version("yosys", "-V"), version("iverilog", "-V")]
            report["existing"] = existing(Path(tmp), binary)
            irq = run_sessions(binary, 10, edits.walk, edits.measure)
            report["walk"] = irq["configurations"]
            report["rebuilds"] = {name: row.get("rebuilt", row["outcome"])
                                  for name, row in irq["session"]["schedule"].items()}
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
