"""Check the same draft with a selected set, then with every declared test."""
import json

from experiments.stage72 import require
from .controls import FORMAT, HUB_LIBS, TAIL


def review(run, work, top, plan, changes, code, *args):
    (work / "plan.json").write_text(json.dumps(plan))
    cmd = ("assist", top, *args, "--review", "plan.json", "--compact")
    (work / "snapshot.json").write_bytes(run(*cmd))
    draft = (*cmd, "--baseline", "snapshot.json",
             *(a for item in changes for a in ("--replace", item)))
    raw = run(*draft, status=code)
    (work / "preview.json").write_bytes(raw)
    selected = json.loads(raw)["review"]
    full = json.loads(run(*draft, "--full", status=code))["review"]
    require(full["selection"]["scope"] == "full" and not full["selection"]["deferred"], full)
    require(set(full["tests"]) == {t["name"] for t in plan["tests"]}, full)
    for item in (selected, full):
        require(item["status"] == ("checked" if code == 0 else "rejected"), item)
        require(item["draft"] == ("preview" if code == 0 else "discarded"), item)
        require(item["intent"]["kind"] == plan["intent"]["kind"], item)
    for name in selected["selection"]["selected"]:
        require(selected["tests"][name] == full["tests"][name], name)
    require(selected["intent"]["uncovered"] == full["intent"]["uncovered"], changes)
    return selected


def mistake(report, name, expected):
    error = report["tests"][name]["diagnostic"]
    require(error["code"] == "E_MISMATCH" and
            tuple(error["event"][k] for k in ("index", "phase", "signal", "expected", "actual"))
            == expected, error)


def priority(run, work, first):
    spec = json.loads((work / "legacy.json").read_text())
    spec["intent"] = dict(kind="fix", witness="stall", triggers={
        "stall": dict(domain="default", inputs=dict(flush=1, take=0))})
    wrong = review(run, work, "hold.xdl", spec, ["hold.xdl=partial.xdl"], 1)
    mistake(wrong, "priority", first["priority"])
    require(wrong["selection"]["deferred"] == ["short"], wrong)
    require(wrong["intent"]["decisions"]["priority"]["run"] == "distinct_trace", wrong)
    trigger = wrong["intent"]["evidence"]["stall"]["first_trigger"]
    require(trigger == {"index": 3, "observed": 3}, trigger)

    traced = json.loads(run("trace", "partial.xdl", "--sim", "conflict.jsonl",
                            "--mismatch", "preview.json", "--json"))
    require(traced["scope"] == "observed" and traced["query"]["sample"] == 2, traced)
    require(any(row["path"] == "hold.value" and row["value"] == 5 for row in traced["rows"]), traced)
    require(any(choice["selected"] == "then" and choice["control"] == 1
                for row in traced["rows"] for choice in row.get("choices", [])), traced)

    fixed = review(run, work, "hold.xdl", spec, ["hold.xdl=fixed.xdl"], 0)
    require(fixed["intent"]["uncovered"] == [], fixed)
    before = fixed["intent"]["evidence"]["stall"]["original"]["diagnostic"]["event"]
    require((before["index"], before["signal"], before["actual"]) == (3, "value", 9), before)
    # A condition observed only during reset is not a capture.
    spec["intent"]["triggers"]["stall"] = dict(inputs=dict(rst=1))
    reset = review(run, work, "hold.xdl", spec, ["hold.xdl=fixed.xdl"], 1)
    require(reset["intent"]["uncovered"] == [dict(test="stall", reason="uncovered_trigger")],
            reset)
    spec["intent"] = dict(kind="refactor")
    grouped = review(run, work, "fixed.xdl", spec, ["fixed.xdl=grouped.xdl"], 0)
    require(grouped["intent"]["evidence"]["priority"]["matched_samples"], grouped)


def width(run, work, first):
    spec = dict(intent=dict(kind="fix", witness="stall"),
                tests=[dict(name="stall", sim="drop.jsonl", outputs=["value"])])
    trunc = ["hold.xdl=truncated.xdl"]
    review(run, work, "hold.xdl", spec, trunc, 0)
    spec["tests"][0]["sim"] = "wide.jsonl"
    wrong = review(run, work, "hold.xdl", spec, trunc, 1, "-P", "W=9")
    mistake(wrong, "stall", first["wide"])
    review(run, work, "hold.xdl", spec, ["hold.xdl=fixed.xdl"], 0, "-P", "W=9")


def clocks(run, work, first):
    spec = dict(intent=dict(kind="refactor"),
                tests=[dict(name="edges", events="edges.jsonl", outputs=["value"]),
                       dict(name="idle", sim="idle.jsonl", outputs=["ready"])])
    wrong = review(run, work, "fixed.xdl", spec, ["fixed.xdl=falling.xdl"], 1)
    mistake(wrong, "edges", first["edge"])
    require(wrong["selection"]["scope"] == "full" and wrong["impacted_outputs"] is None, wrong)

    trigger = dict(domain="default", inputs=dict(flush=1, take=0, data=3))
    spec["intent"] = dict(kind="feature", witness="edges", triggers=dict(edges=trigger))
    change = ["falling.xdl=fixed.xdl"]
    stopped = review(run, work, "falling.xdl", spec, change, 1)
    require(stopped["intent"]["uncovered"] == [dict(test="edges", reason="uncovered_trigger")],
            stopped)
    trigger["inputs"]["data"] = 4
    active = review(run, work, "falling.xdl", spec, change, 0)
    hit = active["intent"]["evidence"]["edges"]["first_trigger"]
    require(hit == dict(index=7, observed=7), hit)


def wiring(run, work):
    spec = json.loads((work / "review.json").read_text())
    spec["intent"] = dict(kind="feature", witness="bus")
    swapped = [*FORMAT, TAIL]
    wrong = review(run, work, "hub.xdl", spec, swapped, 1, *HUB_LIBS)
    require(wrong["intent"]["uncovered"] == [
        dict(reason="unchecked_connection", path="hub.tx_b.tail")], wrong)
    require(all(test["status"] == "passed" for test in wrong["tests"].values()), wrong)
    wiring = json.loads((work / "wiring.json").read_text())
    wiring["checks"]["hub.tx_b.tail"] = ["input", 1, "tail_b"]
    (work / "sources.json").write_text(json.dumps(wiring))
    spec["wiring"] = "sources.json"
    bad = review(run, work, "hub.xdl", spec, swapped, 1, *HUB_LIBS)
    require(bad["wiring"]["diagnostic"]["code"] == "E_WIRING", bad)
    review(run, work, "hub.xdl", spec, FORMAT, 0, *HUB_LIBS)


def detectors(run, work):
    stall = dict(name="stall", sim="drop.jsonl")
    collision = dict(name="priority", sim="conflict.jsonl")
    trial = dict(tests=[stall], probes=[collision], mutants=[dict(
        name="capture_first", file="fixed.xdl",
        changes=[["flush ? 0 : (take ? data : saved)", "take ? data : (flush ? 0 : saved)"]])])
    faults = work / "mutants.json"
    cmd = ("mutants", "fixed.xdl", "--plan", "trial.json")
    (work / "trial.json").write_text(json.dumps(trial))
    faults.write_bytes(run(*cmd, status=1))
    require(json.loads(faults.read_bytes())["missed"] == ["capture_first"], "expected missed mutant")
    plan = json.loads((work / "legacy.json").read_text())
    plan["intent"] = dict(kind="fix", witness="stall", mutations=faults.name)
    draft = ["hold.xdl=fixed.xdl"]
    missed = review(run, work, "hold.xdl", plan, draft, 1)
    require(missed["intent"]["uncovered"] == [
        dict(reason="mutation", name="capture_first", status="missed")], missed)
    trial["tests"].extend(trial.pop("probes"))
    (work / "trial.json").write_text(json.dumps(trial))
    faults.write_bytes(run(*cmd))
    require(json.loads(faults.read_bytes())["mutants"]["capture_first"]["detected_by"]
            == ["priority"], "expected priority detector")
    old = run("assist", "hold.xdl", "--review", "plan.json", "--compact",
              "--baseline", "snapshot.json", "--replace", draft[0], status=2)
    require(json.loads(old)["diagnostic"]["code"] == "E_STALE", old)
    detected = review(run, work, "hold.xdl", plan, draft, 0)
    require(detected["intent"]["decisions"]["priority"]["run"] == "mutation_detector", detected)
    plan["tests"][2]["sim"] = "idle.jsonl"
    stale = review(run, work, "hold.xdl", plan, draft, 1)
    require(stale["intent"]["uncovered"] == [
        dict(reason="detector_changed", name="capture_first", test="priority")], stale)
