"""Rebuild and witness the bounded and permanently unresolved cases."""
import argparse
import json
from pathlib import Path
import shutil

from xumi_tools.coverage import require
from ..stage5.runner import edit
from ..stage7d.measure import digest
from ..syntax.verify_rtl import run
from . import CLOCKS, DATA, HERE, LEVELS, RESETS, SOURCE, WIDTHS, counts, extract
from .reach import (AUTHORIZE, BOTH, DRAIN, GIVE_UP, LOST, OFFER, RX, TAKE, TX, WAIT0, WAIT1,
                    close, progress)

FAULTS = {
    "forget": (1, "visible & (committed | apply_now)", "visible & !lost & (committed | apply_now)", "effect"),
    "resume": (2, "(lost | unknown_result)", "lost", "uncertain"),
    "automatic": (3, "unknown_result & give_up & !lost", "unknown_result & !lost", "abandoned"),
    "early_safe": (2, "idle & freeze", "!request & freeze", "safe"),
}


def prepare(work, compiler, mode, mutation=None):
    work.mkdir()
    source = work/SOURCE.name
    text = SOURCE.read_text()
    source.write_text(text if mutation is None else edit(text, *mutation))
    command = [compiler, SOURCE.name, "-P", f"MODE={mode}"]
    circuit = extract(work, command)
    info = dict(mode=mode, source=digest(source), verilog=digest(work/"dut.v"),
                cold_zero_bits=len(circuit.q), gates=len(circuit.program))
    return command, circuit, info


def replay(work, command, circuit, label, steps):
    state, sent, outputs = 0, 0, {}
    effects, abandoned, safe = [], [], []
    vectors = []
    for pos, (data, edges) in enumerate([[0, BOTH], *steps]):
        inp = {pin: data >> i & 1 for i, pin in enumerate(DATA)}
        inp.update(dict.fromkeys(RESETS, int(pos == 0)))
        for slot, clocks in enumerate((0, edges, 0)):
            inp.update({pin: clocks >> i & 1 for i, pin in enumerate(CLOCKS)})
            levels, successors = list(circuit.table(state))[data]
            outputs = dict(zip(LEVELS, levels, strict=True))
            outputs["serial"], outputs["total"] = counts(state)
            row = dict(inputs=inp.copy())
            if pos or slot:
                row["expect"] = outputs
            vectors.append(row)
            if slot == 0 and pos:
                if outputs["safe"]:
                    safe.append(pos)
                if edges & RX and outputs["effect"]:
                    effects.append(sent)
                if edges & RX and outputs["abandoned"]:
                    abandoned.append(sent)
                if edges & TX and inp["offer"] and outputs["ready"]:
                    sent += 1
                state = successors[edges]
    path = work/f"{label}.jsonl"
    path.write_text("".join(json.dumps(row)+"\n" for row in vectors))
    lines = run(work, *command, "--events", path.name, "--known-bits").splitlines()
    require(json.loads(lines.pop()) == dict(events=len(vectors), checked=len(vectors)-1,
            engine="interpreter", status="ok"), "incomplete replay")
    for n, (line, row) in enumerate(zip(lines, vectors, strict=True), 1):
        rec = json.loads(line)
        require(rec["event"] == n, "event out of order")
        if "expect" in row:
            require(rec["after"] == {k: dict(known=(1 << WIDTHS[k])-1, value=v)
                                      for k, v in row["expect"].items()}, f"unknown or wrong at event {n}")
    return dict(events=len(vectors), vectors=digest(path), final_q=state, accepted=sent, safe_before=safe,
                outputs=outputs, effects=effects, abandoned=abandoned)


def ambiguous(work, command, circuit, graph):
    # Align two histories, including a common explicit abandonment of slot
    # one. Only the two service opportunities differ (take asserted once).
    by_phase = [{q for q, p in graph["parents"] if p == kind} for kind in (WAIT0, WAIT1)]
    require(by_phase[0] == by_phase[1], "missing pair for a service history")
    result = dict(aliases=len(by_phase[0]))
    for first in (True, False):
        steps = []
        for i, apply in enumerate((first, not first)):
            steps += [[OFFER, TX]]+[[0, RX]]*3+[[TAKE if apply else 0, RX], [LOST, RX]]
            if not i:
                steps += [[GIVE_UP, RX]]+[[0, TX]]*3+[[0, RX]]*3+[[0, TX]]*2
        label = "before" if first else "after"
        proof = replay(work, command, circuit, label, steps)
        require(proof["effects"] == [1 if first else 2] and proof["abandoned"] == [1]
                and proof["outputs"]["uncertain"] and proof["final_q"] in by_phase[0],
                "unexpected ambiguous history")
        result[label] = proof
        released = replay(work, command, circuit, label+"_released", steps+[[AUTHORIZE, BOTH]]*9)
        require(released["outputs"]["safe"] and not released["safe_before"]
                and released["effects"] == proof["effects"] and released["abandoned"] == [1, 2],
                "explicit abandonment failed")
        result[label+"_released"] = released
    require(result["before"]["final_q"] == result["after"]["final_q"], "distinguishable by Q")
    return result


def verify(work, compiler, mode):
    command, circuit, result = prepare(work, compiler, mode)
    graph = close(circuit, mode)
    require("error" not in graph, f"incorrect mode {mode}: {graph.get('error')}")
    result.update(coverage=graph["coverage"])
    for kind, data in (("drain", DRAIN), ("authorized", AUTHORIZE)):
        bound = progress(graph, data)
        steps = bound["prefix"] + [[data, e] for interval in bound["rounds"] for e in interval]
        proof = replay(work, command, circuit, kind, steps)
        require(not proof["safe_before"] and proof["outputs"]["safe"]
                and proof["effects"] == [1], "loose bound")
        result[kind] = dict(bound=bound, replay=proof)
    unresolved = [[OFFER, TX], [0, RX], [0, RX], [LOST, RX]]
    if mode == 2:
        proof = replay(work, command, circuit, "stalled", unresolved+[[AUTHORIZE, BOTH]]*14)
        require(proof["outputs"]["uncertain"] and not proof["effects"] and not proof["abandoned"]
                and not proof["safe_before"], "unexpected implicit recovery")
        result["stalled"] = proof
    if mode == 3:
        result["histories"] = ambiguous(work, command, circuit, graph)
    return result


def mutation(work, compiler, name):
    mode, old, new, port = FAULTS[name]
    command, circuit, result = prepare(work, compiler, mode, (old, new))
    failure = close(circuit, mode)
    require(failure.get("error") == [port], f"undetected or different fault {name}")
    proof = replay(work, command, circuit, name, failure["trace"]+[[DRAIN, BOTH]]*14)
    if name in ("forget", "resume"):
        require(proof["effects"] and (name != "forget" or proof["effects"] == [1, 1]),
                "failed to expose unsafe service")
    elif name == "automatic":
        require(proof["abandoned"] == [1], "failed to observe abandonment")
    else:
        require(len(failure["trace"]) in proof["safe_before"], "safe fault unobserved")
    return dict(result, failure=failure, replay=proof)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    args.out.mkdir(parents=True)
    report = dict(compiler=digest(compiler), yosys=digest(Path(shutil.which("yosys"))),
                  version=run(args.out, "yosys", "-V").strip(), modes={}, faults={})
    for mode in (1, 2, 3):
        case = verify(args.out/f"mode{mode}", compiler, mode)
        report["modes"][str(mode)] = case
        print(mode, case["coverage"], case["drain"]["bound"]["worst"])
    for name in FAULTS:
        case = mutation(args.out/name, compiler, name)
        report["faults"][name] = case
        print(name, case["failure"])
    (args.out/"results.json").write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")
    if args.compare:
        old = json.loads((HERE/"results.json").read_bytes())
        require(dict(old, compiler=report["compiler"]) == report, "changed reachability results")


if __name__ == "__main__":
    main()
