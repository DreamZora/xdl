"""Check transparent latches, edge controls and the independent level crossing."""

import argparse
from dataclasses import replace
from itertools import product
import json
from pathlib import Path
import subprocess
import tempfile

from experiments.stage91.state.cases import channels, clocks, replace_once
from experiments.stage91.state.__main__ import vectors, verify_trace
from experiments.stage91.state.replay import replay, require, run

FORMATS = ("v", "sv", "rtlil", "gates")


def level():
    """Read the calendar independently of the expected values in level.jsonl."""
    case = next(c for c in channels() if c.name == "level")
    prev_src, prev_dst = case.events[0][0][:2]
    held = meta = seen = "x"
    release = 0
    for n, ((src, dst, rst, rst_n, data), expected) in enumerate(case.events, 1):
        # Read held *before* a simultaneous source edge.
        if not rst_n:
            meta = seen = "0"
            release = 2
        elif prev_dst and not dst:
            if release:
                release -= 1
            else:
                seen, meta = meta, held
        if src and not prev_src:
            held = "0" if rst else str(data)
        require(f"{held} {seen}" == expected, ("level reference", n, held, seen, expected))
        prev_src, prev_dst = src, dst
    return case


def cases():
    for case in clocks():
        if case.name in ("rising", "falling"):
            active = int(case.name == "rising")
            # Seed each transition through the pins, not an internal state override.
            last = case.events[-1][1]
            for q, old, new, rst_n, enable, d in product(range(2), repeat=6):
                if (old, new) == (1 - active, active):
                    result = (d if enable else q) if rst_n else 0
                else:
                    result = q
                case.events.extend([((1 - active, 1, 0, 0), last),
                                    ((active, 1, 1, q), str(q)),
                                    ((old, 1, 0, 0), str(q)),
                                    ((new, rst_n, enable, d), str(result))])
                last = str(result)
            yield case
        elif case.name in ("high", "low"):
            opened = int(case.name == "high")
            for seed, gate0, d0, gate1, d1 in product(range(2), repeat=5):
                q0 = d0 if gate0 == opened else seed
                q1 = d1 if gate1 == opened else q0
                case.events.extend([((opened, seed), str(seed)),
                                    ((gate0, d0), str(q0)), ((gate1, d1), str(q1))])
            yield case
    yield level()


def faults(case):
    def edit(old, new):
        return replace(case, xumi=replace_once(case.xumi, old, new))

    # Expected first mismatch (event, signal, actual) or static rejection before event 1.
    if case.name in ("rising", "falling"):
        other = "rising" if case.name == "falling" else "falling"
        yield "polarity", edit(case.name, other), (2, "q", None)
        yield "ignore_enable", edit("enable ? d : sample", "d"), (6, "q", 0)
    elif case.name in ("high", "low"):
        other = "high" if case.name == "low" else "low"
        yield "polarity", edit("latch " + case.name, "latch " + other), (1, "q", 0)
        yield "invert", edit("q = d", "q = !d"), (2, "q", 1)
        # A closing gate is not an active edge. Check that taking d here fails.
        events = case.events.copy()
        index = 20 if case.name == "high" else 18
        controls, value = events[index - 1]
        require(controls == (int(case.name == "low"), 1) and value == "0", controls)
        events[index - 1] = (controls, "1")
        yield "take_on_close", replace(case, events=events), (index, "q", 0)
    else:
        yield "bypass", edit("sync_level sampled", "let sampled"), None
        yield "hidden", edit("seen_out = sampled", "seen_out = !held"), None
        yield "direct_release", edit("async_sync", "async"), (10, "seen_out", 1)
        yield "wrong_edge", edit("falling", "rising"), (14, "seen_out", 0)
        yield "src_async", edit("sync high", "async high"), (1, "held_out", 0)
        # Change only the requirement: every pulse should arrive. Level synchronization
        # cannot satisfy this stronger contract after the destination clock stops.
        events = case.events.copy()
        events[30] = (events[30][0], "0 1")
        yield "pulse_required", replace(case, events=events), (31, "seen_out", 0)


def hardware(cwd, exe, case):
    for fmt in FORMATS:
        design = run(cwd, exe, "case.xum", "--emit", fmt)
        replay(cwd, case, fmt, design)


def witness(cwd, exe, name, mutant, fault, destination):
    (cwd / "case.xum").write_text(mutant.xumi)
    text, _ = vectors(mutant, True)
    (cwd / "events.jsonl").write_text(text)
    request = {"version": 1, "top": "case.xum", "events": "events.jsonl", "capture": True}
    process = subprocess.run(
        [exe, "--session-v1"], input=json.dumps(request) + "\n", cwd=cwd, text=True,
        timeout=20, capture_output=True)
    require(process.returncode == 1, (name, process.returncode, process.stderr))
    answer = json.loads(process.stdout)
    diag = answer["diagnostic"]
    source = diag["primary"]
    line = mutant.xumi.splitlines()[source["line"] - 1]
    word = line[source["column"] - 1:source["end_column"] - 1]
    require(not answer["ok"] and source["file"] == "case.xum" and word, diag)
    if fault is None:
        require(diag["code"] == "E_CDC" and word == "held" and diag["event"] is None
                and not answer.get("trace"), diag)
    else:
        index, signal, actual = fault
        rows = [json.loads(row) for row in text.splitlines()]
        expected = rows[index - 1]
        require(diag["code"] == "E_MISMATCH" and diag["secondary"]["line"] == index
                and diag["event"] == {
                    "kind": "event", "index": index, "phase": "after", "signal": signal,
                    "expected": expected["expect"][signal], "actual": actual,
                    "inputs": expected["inputs"],
                }, diag)
        require(answer.get("trace", []) == [
            {"event": n, "after": row["expect"]} for n, row in enumerate(rows[:index - 1], 1)
        ], (name, answer.get("trace")))
        # Match the independently predicted faulty observation, including its prefix,
        # on actual hardware exports. Never feed the interpreter trace to the testbench.
        prefix = mutant.events[:index]
        tx, pattern = prefix[-1]
        bits = pattern.split()
        bits[mutant.outputs.split().index(signal)] = "x" if actual is None else str(actual)
        prefix[-1] = tx, " ".join(bits)
        hardware(cwd, exe, replace(mutant, events=prefix))

    path = destination / (name + ".json")
    path.write_text(json.dumps(answer["bundle"]) + "\n")
    # The replay must not resolve the live source, even if it is present elsewhere.
    with tempfile.TemporaryDirectory() as empty:
        check = json.loads(run(empty, exe, "--replay-bundle", path))
        require(check["ok"] and check["reproduced"] and check["diagnostic"] == diag, check)
    return {"code": diag["code"], "at": source, "expression": word, "event": diag["event"]}


def check_case(cwd, exe, case, destination):
    def trace():
        (cwd / "case.xum").write_text(case.xumi)
        (cwd / "events.jsonl").write_text(vectors(case, True)[0])
        result = run(cwd, exe, "case.xum", "--events", "events.jsonl", "--known-bits")
        verify_trace(case, result, True)
        return result

    baseline = trace()
    hardware(cwd, exe, case)
    failures = {}
    for name, mutant, fault in faults(case):
        failures[name] = witness(cwd, exe, case.name + "-" + name, mutant, fault, destination)
        require(trace() == baseline, (case.name, name, "recovery"))
    return {"events": len(case.events), "formats": FORMATS, "counterexamples": failures}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--bundles", type=Path, default=Path("target/stage98/sampling"))
    args = parser.parse_args()
    bundles = args.bundles.resolve()
    bundles.mkdir(parents=True, exist_ok=True)
    exe = args.compiler.resolve()
    with tempfile.TemporaryDirectory() as tmp:
        result = {c.name: check_case(Path(tmp), exe, c, bundles) for c in cases()}
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
