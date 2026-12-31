"""Rebuild the gates, prove the cold base, close the graph and replay witnesses."""
import argparse
import json
from pathlib import Path
import shutil

from xumi_tools.coverage import require
from ..stage5.runner import edit
from ..stage7d.measure import digest
from ..syntax.verify_rtl import run
from . import CLOCKS, DATA, LEVEL, NAMES, PORTS, RESETS, TOP, WIDTH, Circuit
from .closure import BOTH, DRAIN, RX, TX, closure, complete, delivered_all, flight, progress

HERE = Path(__file__).resolve().parent
EXAMPLES = HERE.parents[1]/"examples"
SOURCES = ["stage65/RestartMeter.xum", "stage65/RestartFence.xum",
           "stage64/EventQueue.xum", "stage61/Toggle.xum"]


def prepare(work, compiler, case):
    work.mkdir()
    command, sources = [compiler], {}
    for path in SOURCES:
        src = EXAMPLES/path
        text = src.read_text()
        if case == "ghost" and src.name == "RestartMeter.xum":
            text = edit(text, "offer = offer & !fence.tx_busy", "offer = offer")
        if case == "deadlock" and src.name == "RestartFence.xum":
            for side in ("tx", "rx"):
                old = f"next {side}_response = {side}_peer"
                text = edit(text, old, old + f" & !{side}_request")
        (work/src.name).write_text(text)
        sources[path] = digest(work/src.name)
        if len(command) > 1:
            command.append("--lib")
        command.append(src.name)
    run(work, *command, "--emit", "v", "-o", "dut.v")
    # sat -seq advances every FF. Use it only for the joint synchronous reset
    # implication, never as a multiclock transition relation.
    prove = " ".join(f"-prove {q} 0" for q in dict.fromkeys(NAMES))
    script = (f"read_verilog dut.v; hierarchy -check -top {TOP}; proc; flatten; techmap; "
              "opt_clean; check -assert; write_json dut.json; "
              f"sat -seq 2 -set-at 1 tx_rst 1 -set-at 1 rx_rst 1 -prove-skip 1 {prove} -verify")
    log = run(work, "yosys", "-p", script)
    (work/"cold.log").write_text(log)
    require("No constraints for initial state found." in log and
            log.count("Import proof-constraint:") == len(set(NAMES)) and
            "SAT proof finished - no model found: SUCCESS!" in log, "joint cold reset not proved")
    dut = Circuit(json.loads((work/"dut.json").read_bytes())["modules"][TOP])
    return command, dut, dict(sources=sources, verilog=digest(work/"dut.v"),
                              gates=len(dut.program), cold_zero_bits=len(dut.q))


def replay(work, command, dut, label, steps, start=None):
    """Compare every observable bit before and after each step with the Xumi interpreter."""
    vectors = []
    state = sent = received = accepted = delivered = 0
    history = [state]
    for pos, (data, clocks) in enumerate([[0, BOTH], *steps]):
        inputs = {k: (data >> i) & 1 for i, k in enumerate(DATA)}
        inputs.update(dict.fromkeys(RESETS, int(pos == 0)))
        for phase, edges in enumerate((0, clocks, 0)):
            inputs.update({k: (edges >> i) & 1 for i, k in enumerate(CLOCKS)})
            d, levels = dut.evaluate(state)
            outputs = dict(zip(LEVEL, ((x >> data) & 1 for x in levels), strict=True))
            outputs.update(sent=sent, received=received, queued=state & 3)
            if pos == 0 and phase == 0:
                # No visible expectations on the uninitialised circuit.
                vectors.append(dict(inputs=inputs.copy()))
            else:
                vectors.append(dict(inputs=inputs.copy(), expect=outputs))
            if phase == 0 and pos:
                push = inputs["offer"] & outputs["ready"]
                give = inputs["take"] & outputs["pending"]
                if clocks & TX:
                    accepted += push
                    sent = 0 if inputs["tx_restart"] else (sent+push) % 8
                if clocks & RX:
                    delivered += give
                    received = 0 if inputs["rx_restart"] else (received+give) % 8
                mask = (0, *dut.masks, -1)[clocks]
                sampled = sum(((x >> data) & 1) << i for i, x in enumerate(d))
                state ^= (sampled ^ state) & mask
                history.append(state)
    path = work/(label+".jsonl")
    path.write_text("".join(json.dumps(row)+"\n" for row in vectors))
    lines = run(work, *command, "--events", path.name, "--known-bits").splitlines()
    require(json.loads(lines.pop()) == dict(events=len(vectors), checked=len(vectors)-1,
            engine="interpreter", status="ok"), "incomplete interpreter replay")
    for n, (line, vector) in enumerate(zip(lines, vectors, strict=True), 1):
        rec = json.loads(line)
        require(rec["event"] == n, "event order")
        if "expect" in vector:
            require(rec["after"] == {k: dict(known=(1 << PORTS[k])-1, value=v)
                                      for k, v in vector["expect"].items()}, f"unknown at event {n}")
    if start is not None:
        require(history[start[0]] == start[1], "entry state mismatch")
    record = dict(events=len(vectors), vectors=digest(path), accepted=accepted,
                  delivered=delivered, last=state, outputs=outputs)
    return history, record


def run_case(work, compiler, case):
    command, dut, result = prepare(work, compiler, case)
    graph = closure(dut, check_protocol=case != "deadlock")
    if case == "ghost":
        require(graph.get("error") == "queue", "injected queue fault missed")
        trail = graph["trace"]
        _, proof = replay(work, command, dut, case, trail+[[DRAIN, BOTH]]*18)
        require(proof["delivered"] > proof["accepted"], "ghost did not reach output")
        return dict(result, failure=graph, replay=proof)
    require("error" not in graph, "unexpected safety failure")
    states = len(graph["parents"])
    result.update(states=states, control_edges=states*64, visits=graph["visits"])
    bound = progress(graph)
    if case == "deadlock":
        require(bound.get("error") == "stuck", "injected progress fault missed")
        trail = bound["trace"]
        history, proof = replay(work, command, dut, case, trail+[[DRAIN, BOTH]]*4,
                                (len(trail), bound["state"]))
        require(len(set(history[-5:])) == 1 and proof["accepted"] > proof["delivered"],
                "no stranded transfer")
        return dict(result, failure=bound, replay=proof)
    require("worst" in bound, "nonterminal fixed point")
    trail = bound["prefix"]
    suffix = [[DRAIN, edge] for interval in bound["rounds"] for edge in interval]
    history, proof = replay(work, command, dut, "worst", trail+suffix, (len(trail), bound["start"]))
    require(complete(history[-1]) and not any(map(complete, history[len(trail):-1]))
            and proof["accepted"] == proof["delivered"], "loose bound")
    # A second rank ignores credit return and fence release. The very same path
    # should attain both worst cases, so replaying it witnesses both bounds.
    delivery = progress(graph, delivered_all)
    index = len(trail) + sum(map(len, bound["rounds"][:delivery["worst"]]))
    require(delivered_all(history[index]) and not any(map(delivered_all, history[len(trail):index])),
            "missing last-delivery witness")
    result.update(bound=bound, delivery_rounds=delivery["worst"],
                  delivery_histogram=delivery["histogram"], replay=proof,
                  counter_pairs=1 << (len(NAMES)-WIDTH))
    for label, step in (("no_rx", [DRAIN, TX]), ("no_take", [0, BOTH])):
        steps = [[1, TX], [0, TX]] + [step]*4
        history, data = replay(work, command, dut, label, steps)
        require(history[-2] == history[-1] and flight(history[-1])
                and data["accepted"] == 1 and data["delivered"] == 0, "missing starvation")
        result[label] = dict(steps=steps, replay=data)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    args.out.mkdir(parents=True)
    report = dict(compiler=digest(compiler), yosys=digest(Path(shutil.which("yosys"))),
                  version=run(args.out, "yosys", "-V").strip())
    for case in ("original", "ghost", "deadlock"):
        r = report[case] = run_case(args.out/case, compiler, case)
        print(case, r.get("states"), r.get("bound", {}).get("worst"), r.get("failure"), r["replay"])
    (args.out/"results.json").write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")
    if args.compare:
        old = json.loads((HERE/"results.json").read_bytes())
        require(dict(old, compiler=report["compiler"]) == report, "changed safety evidence")


if __name__ == "__main__":
    main()
