"""Check direction, state identity, independent pin traces and four hardware formats."""
import argparse
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..baselines.runner import FORMATS, hardware
from ..stage6a.oracle import vectors_text, verify_trace
from ..stage13.cases import Case
from ..stage13.hardware import logic
from ..stage62mul.__main__ import inventory
from ..stage96 import HERE as FLOW, pipeline
from ..stage96.runner import EMIT, equal, paths, session
from xumi_tools.wiring.check import verify

HERE = Path(__file__).resolve().parent
PAIR = [["left", "a.cmd"], ["right", "b.cmd"]]


def control(*, crossed=False, status=False):
    """Precondition each pair of state bits, then test all six command and trip pins."""
    state = [0, 0]
    rows = []

    def step(rst, start_a, cancel_a, start_b, cancel_b, trip_a, trip_b):
        ins = dict(rst=rst, trip_a=trip_a, trip_b=trip_b, left_start=start_a,
                   left_cancel=cancel_a, right_start=start_b, right_cancel=cancel_b)
        results = {}
        for j, side in enumerate(("left", "right")):
            device = j ^ int(crossed)
            start = ins[side + "_start"]
            blocked = (trip_a, trip_b)[device] or ins[side + "_cancel"]
            results[side + "_blocked"] = int(start and blocked)
            results[side + "_active"] = state[device]
            if status:
                results[side + "_tripped"] = (trip_a, trip_b)[device]
            if rst or blocked:
                state[device] = 0
            elif start:
                state[device] = 1
        rows.append((ins, dict(results, left_active=state[int(crossed)],
                               right_active=state[int(not crossed)]), results))

    for a, b, *pins in product((0, 1), repeat=8):
        step(1, 0, 0, 0, 0, 0, 0)
        step(0, a, 0, b, 0, 0, 0)
        step(0, *pins)
    inputs = dict(clk=1, rst=1, trip_a=1, trip_b=1, left_start=1, left_cancel=1,
                  right_start=1, right_cancel=1)
    outputs = dict(left_active=1, left_blocked=1, right_active=1, right_blocked=1)
    if status:
        outputs.update(left_tripped=1, right_tripped=1)
    return Case("control", {}, inputs, outputs, rows, 2)


def link_count(art, top, pairs):
    checked = verify(dict(top=top, links={top: pairs}), {}, art["ir"], art["map"])
    return len(checked["checked"])


def topology(case, art):
    if case.name == "pipeline":
        graph, _, pins = paths(case, "native", art)
        n = case.params["N"]
        links = [["src", "u[0].src"]]
        links.extend([[f"u[{i-1}].dst", f"u[{i}].src"] for i in range(1, n)])
        links.append([f"u[{n-1}].dst", "dst"])
        registers = {f"pipeline.u$gen${i}.held": case.params["W"] + 1 for i in range(n)}
    else:
        graph = {"control": {"a": "interlock", "b": "interlock"}, "interlock": {}}
        links = PAIR
        pins = ["clk", "rst", "trip_a", "trip_b"]
        for side in ("left", "right"):
            pins.extend(side + "_" + name for name in ("start", "cancel", "active", "blocked"))
            if "left_tripped" in case.outputs:
                pins.append(side + "_tripped")
        registers = {"control.a.running": 1, "control.b.running": 1}
    equal(inventory(art["ir"])["registers"], registers, "state ownership")
    fields = link_count(art, case.name, links)
    width = 3 if case.name == "pipeline" else (5 if "left_tripped" in case.outputs else 4)
    equal(fields, len(links) * width, "field coverage")
    return graph, pins, dict(registers=registers, fields=fields, links=len(links))


def mismatch(work, exe, req, text, original, case, graph):
    """Cross both control endpoints; the trip wires still belong to the actual devices."""
    swapped = text.replace("left -> a.cmd", "right -> a.cmd").replace("right -> b.cmd", "left -> b.cmd")
    req_alt = dict(req, overlays={str(work / req["top"]): swapped})
    (work / "cross.jsonl").write_text(vectors_text(control(crossed=True)))
    changed, failure, restored = session(work, exe, [dict(req_alt, sim="cross.jsonl"), req_alt, req])
    equal((changed["ok"], failure["ok"], restored["ok"]), (True, False, True), "swap")
    for key in ("artifacts", "trace"):
        equal(restored[key], original[key], "recovered " + key)
    diag = failure["diagnostic"]
    equal(diag["code"], "E_MISMATCH", "first wrong trip response")
    event = diag["event"]
    first = (30, "before", "right_blocked", 1, 0)
    equal((event["index"], event["phase"], event["signal"], event["expected"], event["actual"]),
          first, "first differing pin")
    art = changed["artifacts"]
    for fmt in FORMATS:
        hardware(work, SimpleNamespace(GRAPH=graph), case, fmt, art[fmt], first, case.state_bits)
    equal(link_count(art, "control", [["right", "a.cmd"], ["left", "b.cmd"]]), 8, "swapped")
    try:
        link_count(art, "control", PAIR)
    except ValueError as e:
        if "expression at control.xum:" not in str(e):
            raise
        return dict(rejected=str(e), first=diag["event"])
    raise ValueError("accepted crossed control endpoints")


def compare(work, exe, case):
    top = case.name
    leaf = FLOW / "slot.xum" if top == "pipeline" else HERE / "interlock.xum"
    status = "left_tripped" in case.outputs
    module = leaf.read_text()
    if status:
        module = module.replace("in blocked: bit", "in tripped: bit, in blocked: bit")
        module = module.replace("drive cmd.active", "drive cmd.tripped = trip\n        drive cmd.active")
    (work / leaf.name).write_text(module)
    (work / "pins.jsonl").write_text(vectors_text(case))
    req = dict(version=1, top=top + ".xum", params=case.params, libs=[leaf.name],
               emit=[*EMIT, "map"], sim="pins.jsonl")
    plain = FLOW if top == "pipeline" else HERE / "plain"
    result = dict(samples=len(case.vectors))
    for label, folder in (("explicit", plain), ("connected", HERE)):
        text = (folder / req["top"]).read_text()
        top_file = work / req["top"]
        if status:
            text = text.replace("in blocked: bit", "in blocked: bit, in tripped: bit")
            if label == "explicit":
                top_file.write_text(text)
                missing, = session(work, exe, [req])
                equal(missing["diagnostic"]["code"], "E_MISSING", "forgot new return drivers")
                result["missing"] = missing["diagnostic"]["message"]
                for endpoint, station in PAIR:
                    text = text.replace(f"drive {endpoint}.blocked",
                                        f"drive {endpoint}.tripped = {station}.tripped\n"
                                        f"        drive {endpoint}.blocked")
        top_file.write_text(text)
        cold, hot = session(work, exe, [req, req])
        if not cold["ok"] or not hot["ok"]:
            raise ValueError(cold.get("diagnostic") or hot.get("diagnostic"))
        equal((cold["plan_reused"], hot["plan_reused"]), (False, True), label)
        for key in ("artifacts", "trace"):
            equal(cold[key], hot[key], label + " reused " + key)
        verify_trace(case, "\n".join(map(json.dumps, cold["trace"])))
        art = cold["artifacts"]
        graph, pins, wires = topology(case, art)
        costs = {}
        for fmt in FORMATS:
            hardware(work, SimpleNamespace(GRAPH=graph), case, fmt, art[fmt], None, case.state_bits)
            raw = json.loads((work / "raw.json").read_text())["modules"][top]
            equal(list(raw["ports"]), pins, fmt + " top port order")
            net = json.loads((work / "mapped.json").read_text())["modules"][top]
            if top == "pipeline":
                net["ports"].update(ready_out=net["ports"]["dst_ready"],
                                    ready_in=net["ports"]["src_ready"])
            costs[fmt] = logic(net)
        if label == "explicit":
            result.update(wires=wires, costs=costs)
        else:
            equal(wires, result["wires"], "endpoints and state")
            equal(costs, result["costs"], "hardware")
            if top == "control" and not status:
                result["swap"] = mismatch(work, exe, req, text, cold, case, graph)
    return result


def run(compiler):
    report = {}
    cases = [(control(), {}), (control(status=True), {})]
    cases.extend(pipeline(n, w) for n, w in [(1, 1), (3, 8), (5, 17)])
    for case, traffic in cases:
        key = "control_added" if "left_tripped" in case.outputs else case.key
        with TemporaryDirectory() as tmp:
            report[key] = compare(Path(tmp), compiler, case)
        if traffic:
            report[key]["traffic"] = traffic
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    print(json.dumps(run(parser.parse_args().compiler.resolve(strict=True)), indent=2))
