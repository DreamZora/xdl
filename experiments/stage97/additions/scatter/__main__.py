"""Check independent traces, including cold outputs, on both sides of synthesis."""

import argparse
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import call, compare, interpreter, require
from experiments.stage92.delay import Case
from experiments.stage92.delay.__main__ import hardware

from .oracle import SHAPES, ports, trace

HERE = Path(__file__).resolve().parent
BASE = HERE.parents[2] / "stdlib"
FAULTS = {
    "partial_group": ("rendezvous", "full == lanes", "full != 0"),
    "repeat_copy": ("broadcast", "repeat(push, N) | waiting", "repeat(push, N) | pending"),
    "lose_copy": ("broadcast", "waiting == 0", "!bit_at(waiting, 0)"),
    "no_replace": ("broadcast", "waiting == 0", "pending == 0"),
    "lane_swap": ("sample_group", "data_in = samples",
                  "data_in = cat(slice(samples, 14, 10), cat(slice(samples, 4, 0), slice(samples, 9, 5)))"),
}


def run_case(exe, top, n, w, fault=None):
    baseline = top == "pair_group"
    params = {"W": w} if baseline else {"W": w, "N": n}
    inputs, outputs = ports(n, w)
    rows, counts = trace(n, w)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        path = work / f"{top}.xum"
        path.write_text((HERE / path.name).read_text())
        root = BASE if baseline else HERE / "lib"
        if fault:
            module, old, new = FAULTS[fault]
            root = copytree(root, work / "mutated")
            edited = path if module == top else root / "trial" / f"{module}.xum"
            source = edited.read_text()
            require(source.count(old) == 1, (edited, old))
            edited.write_text(source.replace(old, new))

        cmd = [exe, path.name, "--library-root", root]
        for key, val in params.items():
            cmd.extend(["-P", f"{key}={val}"])
        actual = interpreter(work, cmd, outputs, rows)
        diff = compare(rows, actual)
        case = Case(f"{top}-{n}-{w}", top, path.read_text(), inputs, outputs, params, rows, counts)
        if fault:
            require(diff, ("missed fault", fault))
            first = min(item["first"] for item in diff.values())
            require(first > 2, (fault, "cold divergence"))
            # Compare all hardware traces of the faulty circuit to the interpreter,
            # preserving the first divergence from the independent specification.
            case.rows = [(pins, got) for (pins, _), got in zip(rows, actual, strict=True)]
            hardware(work, cmd, case)
            return dict(cycle=(first+1)//2, phase="before" if first % 2 else "after",
                        pins={pin: item for pin, item in diff.items() if item["first"] == first})
        require(not diff, (case.name, diff))
        costs = hardware(work, cmd, case)
        require(all(c["flops"] == 2*n*(w+1) for c in costs.values()), (case.name, costs))
        return dict(top=top, params=params, counts=counts, costs=costs)


def run(exe):
    errors = {}
    for name, args, code in (
        ("missing_root", (), "E_IMPORT"),
        ("zero_lanes", ("--library-root", "lib", "-P", "N=0"), "E_PARAM"),
    ):
        error = call(HERE, exe, "sample_group.xum", *args, "--emit", "signature", fails=True)
        require(code in error, error)
        errors[name] = error
    cases = [run_case(exe, "sample_group", n, w) for n, w in SHAPES]
    baseline = run_case(exe, "pair_group", 2, 8)
    faults = {name: run_case(exe, "sample_group", 3, 5, name) for name in FAULTS}
    return dict(cases=cases, two_lane_baseline=baseline, faults=faults, errors=errors)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    args = parser.parse_args()
    print(json.dumps(run(args.compiler.resolve(strict=True)), indent=2))
