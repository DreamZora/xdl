"""Check the smallest constant lane, startup, width changes and a lost log write."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..round2.widths.hardware import ram_source, checksum
from ..round3.scaling.execute import files_for, project
from ..stage5.runner import edit
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest, version
from ..stage8b.hardware.runner import replay, synthesize, TARGETS
from ..stage8b.simulation import trace
from ..stage8b.storage.oracle import Case
from ..stage8b.storage.rtl import bench, bits
from ..syntax.check import packed
from ..syntax.verify_rtl import run
from . import hardware, log, ram
from .reduce import reduce_bit


def simulate(work, command, rows, widths):
    (work / "events.jsonl").write_text(trace.stimuli(rows))
    result = success(invoke(work, command, "--events", "events.jsonl", "--known-bits"))
    diff = trace.compare(rows, widths, result)
    if diff:
        raise ValueError(f"{command}: {diff}")
    return result


def unguarded(work, binary):
    """A data image alone does not initialize the registered read output."""
    case = Case("read_old", 9, 3)
    source = edit(ram_source(case, "current"), "depth D", "depth D init EMPTY")
    (work / "input.xum").write_text(source)
    (work / "empty.hex").write_text("0\n" * 3)
    command = [binary, "input.xum", "-P", "W=9", "-P", "D=3", "--image", "EMPTY=empty.hex"]
    rows = list(ram.defined_rows(case, 128, False))
    rows[0]["before"] = {"q": dict(known=0, value=0)}
    simulate(work, command, rows, case.ports[1])
    expected = [bits(r[p]["q"], case.width) for r in rows for p in ("before", "after")]
    (work / "inputs.bin").write_text("".join(packed(case.ports[0], r["inputs"]) + "\n" for r in rows))
    (work / "tb.sv").write_text(bench(case, len(rows)))
    results = {}
    for target in TARGETS:
        text = success(invoke(work, command, "--emit", target))
        raw, _ = synthesize(work, case, target, text, [0] * 3)
        for file in (raw, "mapped.v"):
            run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", file, "tb.sv")
            actual = run(work, "vvp", "sim").splitlines()
            if actual != (expected if file == raw else ["0xxxxxxxx", *expected[1:]]):
                raise ValueError(f"{file}: unexpected startup-only failure")
        results[target] = dict(raw=expected[0], mapped=actual[0], remaining_matches=len(actual) - 1)
    return results


def changed_width(work, binary, width, depth):
    case = Case("read_old", width, depth)
    rows = list(ram.defined_rows(case, 128, False))
    # Keep the original parameterized source intact. Only the extent of the
    # all-zero data image changes with depth.
    (work / "Ram.xum").write_text(ram.source(False, 128, False))
    command = [binary, "Ram.xum", "-P", f"W={width}", "-P", f"D={depth}", *ram.images(work, False)]
    (work / "empty.hex").write_text("0\n" * depth)
    result = simulate(work, command, rows, case.ports[1])
    outputs = {}
    for target in TARGETS:
        text = success(invoke(work, command, "--emit", target))
        raw, cost = hardware.synthesize(work, case, target, text, [0] * depth)
        replay(work, case, rows, raw, None)
        outputs[target] = cost["mapped"]
    return dict(samples=len(rows), image=digest(work / "empty.hex"), trace=checksum(result), hardware=outputs)


def lost_lane(work, binary):
    files = files_for("explicit", 4, True)
    files["ScaleLog.xum"] = log.source(lost=True)
    command = [binary, *project(work, files, 4), *log.images(work)]
    case = log.case()
    rows = list(log.rows(lost=True))
    normal = list(log.rows())
    result = simulate(work, command, rows, case.ports[1])
    first = trace.compare(normal, case.ports[1], result)
    if first != (4, "after", "history", "00001111", "00000111"):
        raise ValueError(f"wrong first lost-lane difference {first}")
    outputs = {}
    for target in TARGETS:
        text = success(invoke(work, command, "--emit", target))
        raw, cost = hardware.synthesize(work, case, target, text, [0] * 16)
        hardware.replay_log(work, rows, raw, normal)
        outputs[target] = cost["mapped"]
    return dict(samples=len(rows), trace=checksum(result), first=first, hardware=outputs)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    binary = args.compiler.resolve(strict=True)
    if args.json and args.json.resolve() == binary:
        cli.error("use a separate report path")
    data = dict(compiler=digest(binary), iverilog=version("iverilog", "-V"), yosys=version("yosys", "-V"))
    with TemporaryDirectory(prefix="xumi-ram-defined-") as tmp:
        work = Path(tmp)
        data["bit"] = reduce_bit(work, binary)
        data["image_only"] = unguarded(work, binary)
        data["widths"] = {f"W{w}/D{d}": changed_width(work, binary, w, d)
                          for w, d in [(9, 1), (17, 5), (65, 3)]}
        data["lost"] = lost_lane(work, binary)
    if digest(binary) != data["compiler"]:
        raise ValueError("compiler changed during replay")
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n")
    print("opt_dff isolated. Image-only startup mismatch reproduced. "
          "3 shapes and the lost-lane counterexample checked in 4 formats before and after synthesis.")


if __name__ == "__main__":
    main()
