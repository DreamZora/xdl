"""Exercise response deadlines, coverage and solver-to-source replay."""
import argparse
from dataclasses import replace
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

from xumi_tools.properties import Response, replay
from xumi_tools.properties.formal import check
from xumi_tools.verify.formal import READ, run
from xumi_tools.verify.trials import simulate
from .broadcast import vectors


HERE = Path("experiments/stage109")
STREAM = HERE.parent / "stage108"
GUARD = Response("trip", "closed", 2, enable="run")
STREAM_RULE = Response(("valid_in", "ready_in"), "valid_a", 1)


def demand(ok, value):
    if not ok:
        raise ValueError(value)


def guard_trace(guard):
    inputs = [json.loads(x)["inputs"] for x in (HERE / "guard.jsonl").read_text().splitlines()]
    # A separate queue receives enabled samples only, even between resets.
    stages = []
    for row in simulate(guard, GUARD.bind(guard), inputs):
        if row.inputs["rst"]:
            stages = [0, 0]
        elif row.inputs["run"]:
            stages.append(row.inputs["trip"])
            stages.pop(0)
        demand(row.after["closed"] == stages[0], row)
    status = [replay(guard, GUARD, inputs[:n])["status"] for n in (1, 2, 3)]
    demand(status == ["not_triggered", "pending", "unobserved"], status)
    result = replay(guard, GUARD, inputs)
    demand(result["status"] == "sampled", result)
    demand((result["fulfilled"], result["cancelled"], result["premise_lost"]) == (2, 1, 1), result)
    return result


def split_traces(split):
    records = {}
    for width in (1, 8, 17):
        cmd = [*split, "-P", f"W={width}"]
        rows = vectors(width)
        frames = simulate(cmd, STREAM_RULE.bind(cmd), [x[0] for x in rows])
        for frame, (_, before, after) in zip(frames, rows, strict=True):
            demand(frame.before == before and frame.after == after, frame)
        per_lane = []
        for pin in ("valid_a", "valid_b"):
            result = replace(STREAM_RULE, response=pin).check(frames)
            demand(result["status"] == "sampled" and result["fulfilled"] > 0, result)
            per_lane.append(result)
        demand(per_lane[0] == per_lane[1], per_lane)
        records[width] = dict(samples=len(rows), per_lane=per_lane[0])
    return records


def failure(cmd, rule, restored, restored_rule, fmt, path):
    result = check(cmd, rule, target=fmt)
    demand(result["status"] == "counterexample", result)
    first = result["replay"]["first"]
    trace = result["replay"]["trace"]
    demand(any(row["path"] == path for row in trace["rows"]), path)
    # Recheck the identical SAT prefix against the original source and property.
    corrected = replay(restored, restored_rule, result["inputs"])
    demand(corrected["status"] != "counterexample", corrected)
    return dict(inputs=result["inputs"], first=first,
                driver=trace["rows"][0]["driver"], path=path, restored=corrected["status"])


def hardware(cmd):
    return {fmt: run([*cmd, "--emit", fmt]) for fmt in READ}


def investigate(compiler, temp):
    guard = [compiler, HERE / "guard.xum"]
    split = [compiler, STREAM / "split.xum", "--library-root", STREAM / "lib"]
    before = [hardware(cmd) for cmd in (guard, split)]
    report = dict(guard=guard_trace(guard), split=split_traces(split), formal={})

    # Fault 1: turn off protection once the enabled count gets large enough.
    source = (HERE / "guard.xum").read_text()
    bad_guard = temp / "guard.xum"
    bad_guard.write_text(source.replace("        next sensed", """        reg count: uint[3] = 0
        next count = count +% 1
        next sensed""").replace("drive closed = isolated", "drive closed = isolated & (count < 5)"))
    # Fault 2: the broadcast only stores the new copies if A is already ready.
    root = temp / "lib"
    shutil.copytree(STREAM / "lib", root)
    child = root / "trial/broadcast.xum"
    child.write_text(child.read_text().replace("repeat(push, N)",
                                               "repeat(push & bit_at(ready_out, 0), N)"))
    for fmt in READ:
        checks = {}
        for name, cmd, rule, depth, want in [
            ("guard", guard, GUARD, 8, "proved"),
            ("accept_a", split, STREAM_RULE, 8, "proved"),
            ("accept_b", split, replace(STREAM_RULE, response="valid_b"), 8, "proved"),
            ("shallow", [compiler, bad_guard], GUARD, 4, "bounded"),
            ("no_opportunity", guard, GUARD, 2, "unobserved"),
        ]:
            checked = check(cmd, rule, target=fmt, depth=depth)
            demand(checked["status"] == want, checked)
            checks[name] = want
        checks["late_trip"] = failure([compiler, bad_guard], GUARD,
                                      guard, GUARD, fmt, "guard.isolated")
        checks["late_trip"]["driver"]["file"] = bad_guard.name
        checks["lost_accept"] = failure([compiler, STREAM / "split.xum", "--library-root", root],
                                        STREAM_RULE, split, STREAM_RULE, fmt, "split.fanout.pending")
        checks["missing_premise"] = failure(guard, replace(GUARD, enable=None),
                                            guard, GUARD, fmt, "guard.isolated")
        checks["request_not_accepted"] = failure(split, replace(STREAM_RULE, trigger="valid_in"),
                                                 split, STREAM_RULE, fmt, "split.fanout.pending")
        report["formal"][fmt] = checks
    for cmd, original in zip((guard, split), before):
        demand(hardware(cmd) == original, "observing a property changed a hardware output")
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", default="target/release/xumi")
    args = cli.parse_args()
    with TemporaryDirectory() as folder:
        report = investigate(args.compiler, Path(folder))
    json.dump(report, sys.stdout, indent=2)
    print()


if __name__ == "__main__":
    main()
