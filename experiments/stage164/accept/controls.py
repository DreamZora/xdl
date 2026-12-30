"""Independent pin observations and legacy review in a read-only mount."""
import json
from pathlib import Path
from shutil import copyfile

from experiments.iteration.standalone import RUNTIME, isolated_run
from experiments.stage72 import require
from experiments.stage156hold.oracle import HERE as HOLD, rows


HERE = Path(__file__).resolve().parent
HUB_LIBS = ("--lib", "frame.xdl", "--lib", "unframe.xdl", "--lib", "bypass.xdl")
UPDATED = ("--lib", "new_frame.xdl", "--lib", "new_unframe.xdl", "--lib", "bypass.xdl")
FORMAT = ("frame.xdl=new_frame.xdl", "unframe.xdl=new_unframe.xdl")
TAIL = "hub.xdl=swapped.xdl"


def setup(work, compiler, static):
    for source in (*HERE.parent.glob("*.xdl"), *HERE.parent.glob("*.jsonl"),
                   HERE / "edges.jsonl", HERE.parent / "legacy.json"):
        copyfile(source, work / source.name)
    good = (work / "fixed.xdl").read_text()
    (work / "falling.xdl").write_text(good.replace("rising(clk)", "falling(clk)"))
    (work / "truncated.xdl").write_text(good.replace("take ? data", "take ? (data & 15)"))
    (work / "grouped.xdl").write_text(good.replace(
        "flush ? 0 : (take ? data : saved)", "(take | flush) ? (flush ? 0 : data) : saved"))
    wide = list(map(json.loads, (work / "drop.jsonl").read_text().splitlines()))
    wide[1]["inputs"]["data"] = wide[1]["expect"]["value"] = wide[2]["before"]["value"] = 257
    (work / "wide.jsonl").write_text("".join(json.dumps(row) + "\n" for row in wide))
    for source in (HOLD / "hub").iterdir():
        if source.suffix in (".xdl", ".json", ".jsonl"):
            copyfile(source, work / source.name)
    for source in (HOLD / "answers/hub/review/1").glob("*.xdl"):
        copyfile(source, work / ("new_" + source.name))
    (work / "swapped.xdl").write_text((work / "hub.xdl").read_text().replace(
        "tail = tail_b", "tail = mark_b"))
    (work / "separate.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows("hub", 5)))
    return isolated_run(work, compiler, runtime=() if static else RUNTIME)


def observe(run, work, design, filename, expected=None, *, args=(), events=False):
    # Do not send expected values to the simulator. Check every supplied pin and phase here.
    vectors = list(map(json.loads, (work / filename).read_text().splitlines()))
    data = "".join(json.dumps({"inputs": v["inputs"]}) + "\n" for v in vectors)
    kind = "event" if events else "sample"
    trace = run(design, *args, "--events" if events else "--sim", "-", data=data.encode())
    records = list(map(json.loads, trace.splitlines()))
    require(records.pop()[kind + "s"] == len(vectors) == len(records), filename)
    first = None
    for n, (row, actual) in enumerate(zip(vectors, records), 1):
        require(actual[kind] == n, actual)
        for key, phase in (("before", "before"), ("expect", "after")):
            if key not in row:
                continue
            require(actual[phase].keys() == row[key].keys(), (n, actual))
            for signal, want in row[key].items():
                got = actual[phase][signal]
                if got != want and first is None:
                    first = n, phase, signal, want, got
    require(first == expected, (design, args, filename, expected, first))
    return first


def baseline(run, work):
    stall = observe(run, work, "hold.xdl", "drop.jsonl", (3, "after", "value", 0, 9))
    priority = observe(run, work, "partial.xdl", "conflict.jsonl", (2, "after", "value", 0, 5))
    for draft in ("fixed.xdl", "grouped.xdl"):
        for stimulus in ("drop.jsonl", "conflict.jsonl", "idle.jsonl"):
            observe(run, work, draft, stimulus)
    observe(run, work, "truncated.xdl", "drop.jsonl")
    wide = observe(run, work, "truncated.xdl", "wide.jsonl", (2, "after", "value", 257, 1),
                   args=("-P", "W=9"))
    observe(run, work, "fixed.xdl", "wide.jsonl", args=("-P", "W=9"))
    observe(run, work, "fixed.xdl", "edges.jsonl", events=True)
    clock = observe(run, work, "falling.xdl", "edges.jsonl", (2, "after", "value", 0, None),
                    events=True)
    observe(run, work, "swapped.xdl", "public.jsonl", args=UPDATED)
    tail = observe(run, work, "swapped.xdl", "separate.jsonl", (10, "after", "wire_b", 82, 83),
                   args=UPDATED)
    observe(run, work, "hub.xdl", "separate.jsonl", args=UPDATED)
    args = ("assist", "hold.xdl", "--review", "legacy.json")
    (work / "base.json").write_bytes(run(*args))
    args += ("--baseline", "base.json", "--replace", "hold.xdl=partial.xdl")
    local = json.loads(run(*args))["review"]
    full = json.loads(run(*args, "--full", status=1))["review"]
    diff = full["tests"]["priority"]["diagnostic"]["event"]
    require(local["selection"]["selected"] == ["stall"] and
            tuple(diff[k] for k in ("index", "phase", "signal", "expected", "actual")) == priority,
            (local["selection"], diff))
    args = ("assist", "hub.xdl", *HUB_LIBS, "--review", "review.json")
    (work / "base.json").write_bytes(run(*args))
    changes = [arg for item in (*FORMAT, TAIL) for arg in ("--replace", item)]
    unchecked = json.loads(run(*args, "--baseline", "base.json", *changes, "--full"))["review"]
    require(unchecked["wiring"]["unchecked_changes"] == ["hub.tx_b.tail"], unchecked["wiring"])
    return dict(stall=stall, priority=priority, wide=wide, edge=clock, tail=tail)
