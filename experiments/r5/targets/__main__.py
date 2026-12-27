"""Execute the independent overlap test on both engines and four output paths."""
import argparse
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ...baselines import runner
from ...stage5.runner import edit
from ...stage7a.runner import invoke
from ...stage7d.measure import digest, version
from .. import targets
from . import FIRST, GRAPH, INPUTS, OUTPUTS, SOURCES, VECTORS, rows, schedule

TOP = Path(SOURCES[0]).name


def faults():
    source = (runner.ROOT / SOURCES[0]).read_text()
    region = source[source.index("reg last_error:"):source.index("next active =")]
    early = edit(region, "reg last_error:", "reg captured: uint[32] = 0\n        reg last_error:")
    early = edit(early, "let payload = hwdata", "let payload = captured")
    early += "next captured = take ? hwdata : captured\n        "
    changes = {
        "early_data": (region, early),
        "new_target": ("let selected = target ?", "let selected = bit_at(haddr, 10) ?"),
        "advance_wait": ("let advance = ready", "let advance = ready | stalled"),
        "short_error": ("let ready = !stalled & !first", "let ready = !stalled"),
        "commit_error": ("let commit = finish & writing & !denied", "let commit = finish & writing"),
        "widen_byte": ("let word = hsize == 2", "let word = (hsize == 2) | byte_access"),
        "stall_reset": ("reg remaining: uint[2] = 0", "reg remaining: uint[2] = 2"),
    }
    if changes.keys() != FIRST.keys():
        raise ValueError("fault inventory changed")
    return {name: (TOP, *change, FIRST[name]) for name, change in changes.items()}


def reset_diagnostic(compiler):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        command = runner.project(work, compiler, targets)
        top = work / TOP
        top.write_text(edit(top.read_text(), "drive hready = ready", "drive hready = rst | ready"))
        result = invoke(work, command, "--emit", "ir")
        detail = "AhbPair.xdl:61:24: E_RESET: reset used as data"
        if result.returncode != 1 or result.stdout or not result.stderr.startswith(detail):
            raise ValueError(f"expected {detail}, got {result.stderr[:256]}")
        return detail


def coverage():
    slots = list(schedule())
    done = [s for s in slots if not s.reset and s.response in ("okay", "error_last")]
    accepted = sum(pins["htrans"] == 2 and before["hready"] and not pins["rst"]
                   for pins, _, before in rows())
    if accepted != len(done)+sum(s.reset and s.owner is not None for s in slots):
        raise ValueError("accepted address count does not balance completions and reset cancellations")
    overlaps = [s for s in done if s.request is not None]
    switches = [s for s in overlaps if s.owner.route[0] != s.request.route[0]
                and s.request.route[0] is not None]
    return dict(samples=len(slots), responses=dict(Counter(s.response for s in slots if not s.reset)),
                accepted=accepted,
                completed=len(done), overlap=len(overlaps), switches=len(switches),
                cross_modes=dict(Counter(("W" if s.owner.data is not None else "R")
                                         + ("W" if s.request.data is not None else "R")
                                         for s in switches)),
                resets=[i for i, s in enumerate(slots, 1) if s.reset],
                size_codes=dict(Counter(str(s.owner.size) for s in done)))


def run(binaries, quick):
    spec = SimpleNamespace(SOURCES=SOURCES, GRAPH=GRAPH, INPUTS=INPUTS, OUTPUTS=OUTPUTS, FAULTS=faults())
    case = runner.interface(spec, list(rows()))
    tools = {e: dict(version=version(path, "--version"), sha256=digest(path))
             for e, path in binaries.items()}
    if not quick:
        tools.update(yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"),
                     vvp=version("vvp", "-V"))
    result = runner.execute(spec, case, binaries, quick)
    if result["vectors_sha256"] != VECTORS:
        raise ValueError("stimulus or expected response changed")
    result.update(tools=tools, coverage=coverage(), engines=list(binaries),
                  reset_diagnostic=reset_diagnostic(binaries["interpreter"]), faults={})
    for name in spec.FAULTS:
        result["faults"][name] = runner.execute(spec, case, binaries, quick, name)
    if any(digest(path) != tools[e]["sha256"] for e, path in binaries.items()):
        raise ValueError("binary changed during replay")
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xdl"))
    cli.add_argument("--orc", type=Path, help="also require explicit LLVM ORC")
    cli.add_argument("--quick", action="store_true", help="skip emission and synthesis")
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    binaries = dict(interpreter=args.compiler.resolve(strict=True))
    if args.orc:
        binaries["orc"] = args.orc.resolve(strict=True)
    if args.json and args.json.resolve() in binaries.values():
        cli.error("choose a separate report path")
    report = run(binaries, args.quick)
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")
    print("AhbPair", report["engines"], list(report.get("hardware", {})), report["coverage"],
          len(report["faults"]), "faults")


if __name__ == "__main__":
    main()
