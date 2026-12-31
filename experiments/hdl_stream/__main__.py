"""Evaluate the current stream library without changing the frozen HDL entries."""
import argparse
import json
from pathlib import Path

from ..stage94.check import check, run
from ..stage94.hx8k import device
from ..stage94.spec import cases
from ..stage94.xumi.native import design

HERE = Path(__file__).resolve().parent


def compare(work, exe, key):
    work.mkdir()
    name, params = design(key)
    source = HERE / (name + ".xum")
    old = HERE.parent / "stage94" / "xumi" / source.name
    flags = ["--library-root", HERE.parents[1] / "stdlib"]
    for k, v in params.items():
        if k != "POLICY":
            flags.extend(["-P", f"{k}={v}"])
    with (work / "stim.jsonl").open("w") as f:
        for inputs, before, after in cases(key):
            row = dict(inputs=inputs, expect=after)
            if before is not None:
                row["before"] = before
            print(json.dumps(row), file=f)
    sim = run(work, exe, source, *flags, "--sim", "stim.jsonl")
    summary = json.loads(sim.splitlines()[-1])
    if summary != dict(engine="interpreter", status="ok", samples=256, checked=256):
        raise ValueError(summary)
    old_options = ["--old", "-P", "POLICY=2"] if name == "fifo" else []
    diff = run(work, exe, "diff", old, source, *flags, "--sim", "stim.jsonl",
               "--json", *old_options)
    (work / "diff.json").write_text(diff)
    replay = json.loads(diff)["behavior"]
    if replay["checked_old"] != 256 or any(replay[phase]["status"] != "matching"
                                           for phase in ("before", "after")):
        raise ValueError((key, replay))
    sv = work / (key + ".sv")
    run(work, exe, source, *flags, "--emit", "sv", "-o", sv)
    report = check(work, sv, key, synth=True)
    report["device"] = device(work, key, report["steps"])
    report["native"] = summary
    report["comparison"] = {phase: replay[phase] for phase in ("before", "after")}
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--compiler", type=Path, required=True)
    args = parser.parse_args()
    root = args.out.resolve()
    root.mkdir(parents=True)
    results = {k: compare(root / k, args.compiler.resolve(), k) for k in ("arb0", "arb1", "fifo2")}
    (root / "report.json").write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n")
