"""Verify two complete callers against independent models and inline alternatives."""
import argparse
from itertools import product
import json
from pathlib import Path
from random import Random
import subprocess
from tempfile import TemporaryDirectory

from ...baselines.runner import check_fault
from ...stage6a.oracle import vectors_text, verify_trace
from ...stage13.cases import Case
from ...stage22.hardware import replay
from ...stage78lang import require
from ...stage97.components import FORMATS, compile_xumi

HERE = Path(__file__).resolve().parent
LEAVES = {"pop_count", "priority_encoder", "magnitude"}


def match_cost(w):
    n = 1 << w
    shift_range = range(-n // 2, n // 2)
    stimuli = [(0, 0, 1, -1), (0, n - 1, n - 1, -n // 2)]
    if w <= 3:
        stimuli.extend(product(range(n), range(n), range(n), shift_range))
    else:
        rng = Random(122 + w)
        for i in range(w):
            stimuli.extend(((0, n - 1, 1 << i, 0), (0, (1 << i) | 1, n - 1, n // 2 - 1)))
        stimuli.extend((rng.randrange(n), rng.randrange(n), rng.randrange(n),
                        rng.choice(shift_range)) for _ in range(256))
    vectors = []
    for a, b, mask, shift in stimuli:
        features = [i for i in range(w) if (mask >> i) & 1 and (a >> i) % 2 != (b >> i) % 2]
        inputs = dict(a=a, b=b, mask=mask, shift=shift % n)
        outputs = dict(mismatches=len(features), found=int(bool(features)),
                       feature=min(features, default=0), cost=len(features) + abs(shift))
        vectors.append((inputs, outputs))
    return Case("match_cost", {"W": w}, dict(a=w, b=w, mask=w, shift=w),
                dict(mismatches=w.bit_length(), found=1, feature=max(1, (w - 1).bit_length()),
                     cost=w + 1), vectors)


def trim_batch(w):
    """Use an ordered list of (channel, correction), never a hardware bitmap."""
    n = 1 << w
    batch = []
    vectors = []
    accepted = issued = cancelled = stalled = 0

    def outputs():
        lane, trim = batch[0] if batch else (0, 0)
        return dict(pending=len(batch), offered=int(bool(batch)), lane=lane,
                    down=int(trim < 0), amount=abs(trim))

    def step(rst, start, targets, delta, take):
        nonlocal accepted, issued, cancelled, stalled
        inputs = dict(rst=rst, start=start, targets=targets, delta=delta % n, take=take)
        before = outputs()
        if rst:
            cancelled += len(batch)
            batch.clear()
        elif batch:
            if take:
                batch.pop(0)
                issued += 1
            else:
                stalled += 1
        elif start:
            batch.extend((i, delta) for i in range(w) if targets >> i & 1)
            accepted += len(batch)
        vectors.append((inputs, outputs(), before))

    step(1, 0, 0, 0, 0)
    step(0, 1, n - 1, -1, 0)
    step(0, 0, 0, min(1, n // 2 - 1), 0)
    step(0, 1, 1, 0, 1)
    step(1, 1, n - 1, 0, 1)
    step(0, 1, n // 2, -n // 2, 0)
    step(0, 1, n - 1, n // 2 - 1, 1)
    rng = Random(1220 + w)
    for k in range(240):
        step(int(k in (51, 79, 182)), int(k % 3 != 0), rng.randrange(n),
             rng.randrange(-n // 2, n // 2), rng.randrange(2))
    while batch:
        step(0, 0, 0, 0, 1)
    require(accepted == issued + cancelled and issued and cancelled and stalled, "batch coverage")
    case = Case("trim_batch", {"W": w},
                dict(clk=1, rst=1, start=1, targets=w, delta=w, take=1),
                dict(pending=w.bit_length(), offered=1, lane=max(1, (w - 1).bit_length()),
                     down=1, amount=w), vectors, 2*w)
    return case, dict(accepted=accepted, issued=issued, cancelled=cancelled, stalled=stalled)


def hardware(work, cmd, case, fault=None):
    meta = json.loads(compile_xumi(work, *cmd, "--emit", "netmap"))
    graph = {symbol: {k: v["definition"] for k, v in unit["instances"].items()}
             for symbol, unit in meta["definitions"].items()}
    costs = {}
    for fmt in FORMATS:
        out = work / fmt
        out.mkdir()
        text = compile_xumi(work, *cmd, "--emit", fmt)
        costs[fmt] = replay(out, case, graph, fmt, text, fault, case.state_bits)
    return costs


def verify(work, exe, case, lib=None, key=None):
    file = case.name + ".xum"
    path = work / file
    cmd = [str(exe), file, "-P", f"W={case.params['W']}"]
    if lib:
        original = (HERE / file).read_text().replace("import trial.", f"import {key}.")
        cmd.extend(("--library-root", str(lib)))
    else:
        original = (HERE / "explicit" / file).read_text()
    path.write_text(original)
    (work / "data.jsonl").write_text(vectors_text(case))
    sim = [*cmd, "--sim", "data.jsonl"]
    verify_trace(case, compile_xumi(work, *sim))
    if lib:
        meta = json.loads(compile_xumi(work, *cmd, "--emit", "netmap"))
        children = {Path(unit["source"]) for symbol, unit in meta["definitions"].items()
                    if symbol != case.name}
        require(children == {lib / key / (name + ".xum") for name in LEAVES}, children)
    costs = hardware(work, cmd, case)
    if not lib or case.params["W"] != 8:
        return dict(costs=costs)

    # Disjoint corruptions: same-width feature mask, pending mask and signed value.
    faults = ([("priority_encoder[W = W](data_in = mismatch)", "priority_encoder[W = W](data_in = mask)",
                (1, "after", "found", 0, 1))] if case.name == "match_cost" else [
        ("pop_count[W = W](data_in = jobs)", "pop_count[W = W](data_in = targets)",
         (2, "before", "pending", 0, 8)),
        ("data_in = saved", "data_in = delta", (3, "before", "down", 1, 0)),
    ])
    errors = {}
    for old, new, failure in faults:
        require(original.count(old) == 1, old)
        path.write_text(original.replace(old, new))
        result = subprocess.run(sim, cwd=work, text=True, capture_output=True, timeout=30)
        position = check_fault(result, cmd, case, failure)
        out = work / failure[2]
        out.mkdir()
        (out / file).write_bytes(path.read_bytes())
        hardware(out, cmd, case, failure)
        errors[failure[2]] = dict(first=failure, position=position)
        path.write_text(original)
        verify_trace(case, compile_xumi(work, *sim))
        recovered = work / (failure[2] + "_restored")
        recovered.mkdir()
        (recovered / file).write_text(original)
        require(hardware(recovered, cmd, case) == costs, "failed to restore original design")
    return dict(costs=costs, faults=errors)


def run(exe, standard):
    lib, key = (standard.resolve(strict=True), "std") if standard else (HERE.parent / "lib", "trial")
    report = {}
    for w in (1, 3, 8, 17):
        for case, counts in ((match_cost(w), {}), trim_batch(w)):
            group = dict(samples=len(case.vectors), **counts)
            with TemporaryDirectory() as tmp:
                group["inline"] = verify(Path(tmp), exe, case)
            with TemporaryDirectory() as tmp:
                group["imported"] = verify(Path(tmp), exe, case, lib, key)
            report[case.key] = group
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--standard", type=Path)
    opts = parser.parse_args()
    print(json.dumps(run(opts.compiler.resolve(strict=True), opts.standard), indent=2, sort_keys=True))
