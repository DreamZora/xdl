"""Recompute reference observations and check both simulation and formal witnesses."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage72 import require
from experiments.stage103.delivery.isolate import playback
from xumi_tools.properties import Cover, Ordered, Past, Response, Stable, replay
from xumi_tools.properties.formal import check
from xumi_tools.verify.formal import interface, READ, run
from xumi_tools.verify.trials import simulate
from .oracle import optical_reference, dispatch_reference, optics, tickets, rows

HERE = Path(__file__).resolve().parent


def artifacts(cmd):
    return {fmt: run([*cmd, "--emit", fmt]).encode() for fmt in READ}


def compare(cmd, vectors, outputs):
    top = interface(cmd)
    frames = simulate(cmd, top, [r["inputs"] for r in vectors])
    for row, frame in zip(vectors, frames, strict=True):
        require(frame.before == row.get("before") and frame.after == row["expect"], (frame, row))
    return playback(top.name, vectors, outputs, designs={top.name: (top.inputs, top.outputs)})


def inject(work, cmd, name, old, new):
    src = Path(cmd[1]).read_text()
    require(src.count(old) == 1, old)
    out = work / (name + ".xum")
    out.write_text(src.replace(old, new))
    return [cmd[0], out]


def first(result, key):
    require(result["status"] == "counterexample", result)
    fault = result["first"]
    require((fault["sample"], fault["phase"], fault["signal"], fault["expected"],
             fault["actual"]) == (key[0], "before", *key[1:]), fault)
    return fault


def solver(rule, good, faulty, source, expected_status):
    results = {}
    for fmt in READ:
        ok = check(good, rule, target=fmt)
        require(ok["status"] == expected_status, ok)
        result = check(faulty, rule, target=fmt)
        require(result["status"] == "counterexample", result)
        fail = result["replay"]
        witness = result["inputs"]
        require(fail["first"]["sample"] == len(witness), fail)
        require(any(r["path"] == source for r in fail["trace"]["rows"]), fail)
        restored = replay(good, rule, witness)
        require(restored["status"] != "counterexample", restored)
        results[fmt] = dict(correct=ok["status"], inputs=witness, first=fail["first"],
                            source=source, restored=restored["status"])
    return results


def investigate(work, compiler):
    photo = [compiler, HERE / "pixel_delay.xum"]
    queue = [compiler, HERE / "dispatch.xum"]
    light, route = list(optics()), list(tickets())
    photo_files, queue_files = artifacts(photo), artifacts(queue)
    report = {
        "optical": compare(photo, list(rows(light, optical_reference)), photo_files),
        "dispatch": compare(queue, list(rows(route, dispatch_reference)), queue_files),
    }

    align = Past("code", "pixel", cycles=2, trigger=("good",), cancel="clear")
    mark = Past("good", "valid", cycles=2, cancel="clear")
    order = Ordered("issue_id", "retire_id", accept=("accepted",), deliver=("retired",),
                    within=3, cancel="clear")
    hold = Stable("offered", "grant", fields=("retire_id",), cancel="clear")
    for cmd, rule, inputs, name in [(photo, align, light, "delay"), (photo, mark, light, "mark"),
                                     (queue, order, route, "order"), (queue, hold, route, "hold")]:
        result = replay(cmd, rule, inputs)
        require(result["status"] == "sampled", result)
        report[name] = result
    issued = report["order"]
    require((issued["accepted"], issued["delivered"], issued["cancelled"],
             issued["peak"], issued["pending"]) == (726, 722, 4, 2, []), issued)
    simultaneous = Cover(("accepted", "retired"))
    report["refill"] = replay(queue, simultaneous, route)
    require(report["refill"]["hits"] == 240 and report["refill"]["first_hit"] == 15,
            report["refill"])

    report["prefixes"] = {}
    for name, cmd, rule, inputs, status in [
        ("no_pixel", photo, align, light[:1] + light[-2:], "not_triggered"),
        ("waiting_pixel", photo, align, light[:2], "pending"),
        ("rolling", photo, mark, light[:4], "sampled"),
        ("idle", queue, order, route[:1] + route[3:6], "not_triggered"),
        ("stall", queue, hold, route[:3], "pending"),
        ("remaining", queue, order, route[:4], "pending"),
        ("no_refill", queue, simultaneous, route[:6], "not_triggered"),
    ]:
        x = replay(cmd, rule, inputs)
        require(x["status"] == status, x)
        report["prefixes"][name] = x

    skip = inject(work, photo, "skip", "0 : captured", "0 : code")
    swapped = inject(work, queue, "swapped", "rp ? right", "(rp ^ (count == 2)) ? right")
    noisy = inject(work, queue, "noisy", "live ? front", "live ? (grant ? front : issue_id)")
    lost = inject(work, queue, "lost", "count -% 1", "0")

    # Two accepted tickets, one retirement. The older existential rule is true.
    old = replay(lost, Response("accepted", "retired", 3), route[:6])
    require(old["status"] == "sampled" and old["fulfilled"] == 2, old)
    require(replay(noisy, order, route[:6])["status"] == "sampled", "changes only on stalls")
    require(replay(skip, mark, light)["status"] == "sampled", "strobe still correctly delayed")
    report["deadline_only"] = old
    report["first"] = {
        "skip": first(replay(skip, align, light), (4, "pixel", 3, 10)),
        "swapped": first(replay(swapped, order, route[:6]), (4, "retire_id", 3, 9)),
        "noisy": first(replay(noisy, hold, route[:6]), (4, "retire_id", 9, 3)),
        "lost": first(replay(lost, order, route[:6]), (6, "retire_id", 9, None)),
    }
    report["formal"] = {
        "delay": solver(align, photo, skip, "pixel_delay.aligned", "proved"),
        "hold": solver(hold, queue, noisy, "dispatch.retire_id", "bounded"),
    }
    for cmd, before in [(photo, photo_files), (queue, queue_files)]:
        require(artifacts(cmd) == before, f"monitor changed outputs of {cmd[1]}")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", default="target/release/xumi")
    args = parser.parse_args()
    with TemporaryDirectory() as temp:
        print(json.dumps(investigate(Path(temp), args.compiler), indent=2))
