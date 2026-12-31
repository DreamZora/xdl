"""Score the calibration holdout and both independent dispatch edits."""

from experiments.holdout import submitted
import argparse
from difflib import SequenceMatcher
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import call, compare, require
from experiments.stage92.delay import Case
from experiments.stage92.delay.__main__ import hardware, interpreted
from .device import mapped
from .oracle import FAULTS, WIDTHS, ports, trace


HERE = Path(__file__).resolve().parent
LIBRARY = HERE.parent / "stage108" / "lib"


def replace(path, needle, change):
    text = path.read_text()
    require(text.count(needle) == 1, needle)
    path.write_text(text.replace(needle, change))


def inject(work, source, fault):
    if fault == "swap_ack":
        replace(source, "ready_out = take", "ready_out = cat(bit_at(take, 0), bit_at(take, 1))")
    elif fault == "stale_revision":
        replace(source, "let tag_b = slice(record_b, W + 2, W)",
                "let tag_b = bit_at(fan.valid_out, 1) ? revision : 0")
    elif fault == "lose_replacement":
        lib = copytree(LIBRARY, work / "fault")
        replace(lib / "trial" / "broadcast.xum", "let push = valid_in & ready",
                "let push = valid_in & ready & (pending == 0)")
        return lib
    else:
        raise ValueError(fault)
    return LIBRARY


def case(exe, top, arm, width, fault=None):
    if top == "calibrate":
        source = HERE / "calibration" / (arm + ".xum")
    elif arm == "original":
        source = HERE / "edit" / "dispatch.xum"
    else:
        source = submitted(HERE / "answers") / arm / "dispatch.xum"
    inputs, outputs = ports(top, width)
    rows, counts = trace(top, width)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        design = work / f"{top}.xum"
        design.write_text(source.read_text())
        args = [exe, design.name, "-P", f"W={width}"]
        if arm == "library":
            args.extend(["--library-root", inject(work, design, fault) if fault else LIBRARY])
        notice = arm == "library" and not (top == "dispatch" and width == 1)
        job = Case(f"{top}-{arm}-{width}", top, design.read_text(), inputs, outputs,
                   {"W": width}, rows, counts, notice)
        actual = interpreted(work, args, job)
        diffs = compare(rows, actual)
        if arm == "original" or fault:
            require(diffs, (job.name, fault))
            first = min(v["first"] for v in diffs.values())
            require(first > 2, ("early cold mismatch", first))
            return dict(cycle=(first + 1) // 2, phase="before" if first % 2 else "after",
                        pins={k: v for k, v in diffs.items() if v["first"] == first})
        require(not diffs, (job.name, diffs))
        costs = hardware(work, args, job)
        return dict(width=width, counts=counts, notice=notice, costs=costs, hx8k=mapped(work, job))


def score(exe, arm):
    base = (HERE / "edit" / "dispatch.xum").read_text()
    final = (submitted(HERE / "answers") / arm / "dispatch.xum").read_text()
    header = base.split("    sync")[0]
    require(header in final and final.count("module ") == 1, arm)
    require(("flow.broadcast" in final) == (arm == "library"), arm)
    change = SequenceMatcher(None, base.splitlines(), final.splitlines()).get_opcodes()
    added = sum(b - a for kind, _, _, a, b in change if kind != "equal")
    removed = sum(b - a for kind, a, b, _, _ in change if kind != "equal")
    times = json.loads((submitted(HERE / "answers") / "times.json").read_text())[arm]
    seconds = (times["end"] - times["start"]) / 1e9
    require(0 < seconds <= 900, times)
    return dict(seconds=seconds, added=added, removed=removed,
                cases=[case(exe, "dispatch", arm, w) for w in WIDTHS["dispatch"]])


def check(exe):
    error = call(HERE, exe, "initial/dispatch.xum", "--emit", "signature", fails=True)
    require(": E_RESET:" in error, error)
    original = case(exe, "dispatch", "original", 5)
    return dict(initial=error, before_edit=original,
                calibration={arm: [case(exe, "calibrate", arm, w) for w in WIDTHS["calibrate"]]
                             for arm in ("direct", "library")},
                faults={f: case(exe, "calibrate", "library", 7, f) for f in FAULTS},
                dispatch={arm: score(exe, arm) for arm in ("library", "plain")})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    exe = parser.parse_args().compiler.resolve(strict=True)
    print(json.dumps(check(exe), indent=2))
