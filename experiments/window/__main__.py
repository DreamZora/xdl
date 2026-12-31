"""Run the raster reference through both interpreter protocols and four outputs."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..example_history import ROOT
from ..stage5.runner import edit
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest, version
from ..stage8b.hardware.runner import TARGETS
from ..stage8b.simulation.runner import corpus_digest, events
from ..stage8b.simulation.trace import implicit, samples
from .hardware import hardware, state
from .oracle import CASES, coverage, model, stimuli

# The archive compares the original source and mutates its concatenation order.
SOURCE = ROOT / "examples/window/Window.xdl"


def packed(order):
    return f"{int.from_bytes(bytes(order), 'little'):072b}"


FAULTS = {
    "bleed": ("(x >= 2)", "(x >= 1)", (21, "after", "valid_out", "0", "1")),
    "swap": ("cat(lower, cat(middle, upper))", "cat(upper, cat(middle, lower))",
             (22, "after", "pixels", packed([1, 2, 3, 10, 11, 12, 19, 20, 21]),
              packed([19, 20, 21, 10, 11, 12, 1, 2, 3]))),
    "drop": ("take & complete", "take & complete & !end_frame",
             (64, "after", "valid_out", "1", "0")),
    "move": ("x -% 2 : out_x", "x -% 2 : (space ? out_x : out_x +% 1)",
             (128, "after", "left", "0110", "0111")),
}


def task(work, binary, orc, case, source, fault=None):
    rows = list(model(case, stimuli(case)))
    report = coverage(case, rows)
    report.update(state=state(case), corpus_sha256=corpus_digest(source, case.params, rows))
    (work / SOURCE.name).write_text(source)
    command = [binary, SOURCE.name]
    for param, value in case.params.items():
        command.extend(("-P", f"{param}={value}"))
    widths = case.ports[1]
    trace = events(work, command, rows, widths, expected=fault)
    report["events_sha256"] = sha256(trace.encode()).hexdigest()
    if fault:
        report["first_difference"] = fault
    else:
        (work / "raster.jsonl").write_text(samples(rows))
        opts = ("--sim", "raster.jsonl")
        out = success(invoke(work, command, *opts))
        implicit(rows, widths, out)
        report["sim_sha256"] = sha256(out.encode()).hexdigest()
        if orc:
            result = invoke(work, [orc, *command[1:]], *opts, "--engine", "orc")
            if (result.returncode != 1 or result.stdout or
                    "E_TARGET: LLVM ORC does not support memory recent" not in result.stderr):
                raise ValueError(f"expected memory rejection, got {result.stderr}")
    mapping = json.loads(success(invoke(work, command, "--emit", "netmap")))
    report["hardware"] = {t: hardware(work, command, case, source, rows, t, mapping, fault)
                          for t in TARGETS}
    return report


def run(binary, orc, quick=False):
    source = SOURCE.read_text()
    report = dict(compiler=digest(binary), orc=digest(orc) if orc else None, quick=quick,
                  source=digest(SOURCE), xumi=version(binary, "--version"), yosys=version("yosys", "-V"),
                  iverilog=version("iverilog", "-V"), vvp=version("vvp", "-V"), designs={})
    with TemporaryDirectory(prefix="xumi-window-") as tmp:
        work = Path(tmp)
        (work / SOURCE.name).write_text(source)
        for param in ("W", "H"):
            result = invoke(work, [binary, SOURCE.name, "-P", f"{param}=2", "--emit", "sv"])
            message = f"E_CONSTRAINT: {param} >= 3 failed"
            if result.returncode != 1 or result.stdout or message not in result.stderr:
                raise ValueError(f"expected {message}, got {result.stderr}")
        for case in CASES[:2] if quick else CASES:
            report["designs"][case.name] = task(work, binary, orc, case, source)
            print(case.name, "PASS")
        report["faults"] = {}
        if not quick:
            for name, (old, new, diff) in FAULTS.items():
                report["faults"][name] = task(work, binary, orc, CASES[0], edit(source, old, new), diff)
                print(name, diff[:3], "PASS")
    if (digest(binary) != report["compiler"] or digest(SOURCE) != report["source"]
            or orc and digest(orc) != report["orc"]):
        raise ValueError("program or input changed during replay")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--orc", type=Path, help="also require explicit ORC rejection")
    parser.add_argument("--quick", action="store_true", help="two configurations, no mutations")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    result = run(args.compiler.resolve(strict=True),
                 args.orc.resolve(strict=True) if args.orc else None, args.quick)
    if args.json:
        args.json.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
