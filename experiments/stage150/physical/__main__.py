"""Validate the three explicitly emitted Xumi adapters against independent traces."""
from argparse import ArgumentParser
from pathlib import Path
from shutil import copytree, which
from tempfile import TemporaryDirectory
import json

from experiments.rtl_map.audit import require
from experiments.stage78lang.replay import call
from experiments.stage96.runner import EMIT, session
from experiments.stage141hold.__main__ import compare, encode, trace
from experiments.stage143fifo.hardware import hardware
from .oracle import sync, crossing

HERE = Path(__file__).resolve().parent
LIBRARY = ("--library-root", "lib")


def observations(rows, mode):
    if mode == "events":
        return [(row["inputs"], row["expect"]) for row in rows]
    # The first synchronous sample is a reset posedge, with no defined
    # prior state. All subsequent samples include setup and post-commit.
    events = []
    for row in rows:
        if "before" in row:
            events.append((row["inputs"] | dict(clk=0), row["before"]))
        events.append((row["inputs"] | dict(clk=1), row["expect"]))
    return events


def corrupt(rows, accepted):
    # Flip the first real transfer. Keep the faulty offer stable through
    # stalls, including pre-edge setup on the dual-clock path.
    result = list(rows)
    for i, row in enumerate(rows[:accepted]):
        pins = row["inputs"]
        if pins["src_valid"] and not pins["rst"]:
            result[i] = row | dict(inputs=pins | dict(src_data=pins["src_data"] ^ 128))
    return result


def first_visible(events):
    for i, (_, outputs) in enumerate(events, 1):
        if outputs["dst_valid"]:
            require(outputs["dst_data"] == 165, outputs)
            return i, "dst_data", 165, 37
    raise ValueError("never observed an offered word")


def check(work, exe, arm, case, engine, full):
    design, rows, counts, _, accepted = case
    mode = "events" if arm == "crossing" else "sim"
    source = arm + ".xum"
    vectors = arm + ".jsonl"
    broken = corrupt(rows, accepted)
    (work / vectors).write_text(encode(rows))
    (work / "bad.jsonl").write_text(encode(broken))
    req = dict(version=1, top=source, engine=engine, library_roots=["lib"])
    good = req | {mode: vectors}
    original, fault, restored = session(work, exe, [
        good, req | {mode: "bad.jsonl"}, good
    ])
    expected = trace(rows, mode, engine)
    for reply in original, restored:
        require(reply["ok"], reply.get("diagnostic"))
        compare(reply["trace"], expected)
    require(not original["plan_reused"] and restored["plan_reused"], arm)
    diag = fault["diagnostic"]
    first = first_visible([(r["inputs"], r["expect"]) for r in rows])
    require(not fault["ok"] and diag["code"] == "E_MISMATCH", diag)
    require(diag["event"]["phase"] == "after" and tuple(
        diag["event"][k] for k in ("index", "signal", "expected", "actual")) == first, diag)
    compare(fault["trace"], expected[:first[0] - 1])
    report = {mode: len(rows), "counts": counts, "first_fault": first}
    if full:
        built, = session(work, exe, [dict(version=1, top=source, library_roots=["lib"], emit=EMIT)])
        require(built["ok"], built.get("diagnostic"))
        artifacts = built["artifacts"]
        report["cost"] = hardware(design, observations(rows, mode), artifacts)
        bad_events = observations(broken, mode)
        visible = first_visible(bad_events)
        hardware(design, bad_events[:visible[0]], artifacts, visible)
    return report


def compare_variants(work, compiler, sources, reports):
    a, b = sources
    require(a[3] == b[3] and [r["inputs"] for r in a[1]] == [r["inputs"] for r in b[1]],
            "sync schedule or delivered stream differs")
    yosys = which("yosys")
    require(yosys, "missing Yosys")
    doc = json.loads(call(work, compiler, "diff", "fifo.xum", "pipeline.xum", *LIBRARY,
                          "--sim", "fifo.jsonl", "--transaction", "dst_valid&dst_ready:dst_data",
                          "--synth", "all", "--yosys", yosys, "--json"))
    run = doc["behavior"]
    txn, = run["transactions"]
    runs = [[i for i, r in enumerate(case[1], 1) if not r["inputs"]["rst"]
             and r["inputs"]["dst_ready"] and r["before"]["dst_valid"]] for case in sources]
    shifted = sum(x != y for x, y in zip(*runs, strict=True))
    require(txn["status"] == "matching" and txn["compared"] == len(a[3])
            and txn["shifted"] == shifted and txn["first_shift"] == [3, 5], txn)
    first = run["first_difference"]
    require(doc["changed"] and run["different"] and run["checked_old"] == len(a[1]), run)
    require(first["index"] == 2 and first["phase"] == "after"
            and first["signal"] in ("dst_data", "dst_valid"), first)
    actual = doc["synthesis"]
    require(actual["status"] == "ok", actual["status"])
    for side, arm in (("old", "fifo"), ("new", "pipeline")):
        for fmt, cost in reports[arm]["cost"].items():
            mapped = actual[side]["generic"][fmt]["mapped"]
            require((mapped["flops"], mapped["comb_cells"], mapped["comb_levels"])
                    == (cost["flops"], cost["combinational"], cost["depth"]), (arm, fmt, mapped, cost))
    return dict(first_difference=first["index"], deliveries=len(a[3]), shifted=shifted,
                first_shift=txn["first_shift"])


def verify(work, exe, library, jit):
    copytree(library, work / "lib")
    cases = dict(fifo=sync(1), pipeline=sync(3), crossing=crossing())
    results = {}
    for config, names in (("local", ("fifo", "pipeline")), ("cross", ("crossing",))):
        contract = HERE.parent / (config + ".json")
        plan = json.loads(call(work, exe, "wiring", "plan", contract, *LIBRARY))
        candidates = {c["choice"]: c for c in plan["candidates"]}
        require(all(arm in candidates for arm in names), candidates)
        for arm in names:
            case = cases[arm]
            candidate = candidates[arm]
            sample = candidate["sampled"]
            require(sample["latency"] == case[2]["first_delay"]
                    and sample["capacity_at_least"] == case[2]["cancelled"], sample)
            text = call(work, exe, "wiring", "emit", contract, arm, *LIBRARY)
            name = arm + ".xum"
            (work / name).write_text(text)
            checked = json.loads(call(work, exe, "wiring", "check", contract, name, *LIBRARY))
            for key in ("sampled", "estimate"):
                require(checked["stream"][key] == candidate[key], (arm, key))
            results[arm] = check(work, exe, arm, case, "interpreter", True)
            results[arm]["logical_state"] = candidate["estimate"]["state_bits"]
            if jit:
                check(work, jit, arm, case, "orc", False)
    results["diff"] = compare_variants(work, exe, [cases["fifo"], cases["pipeline"]], results)
    results["engines"] = ["interpreter", "orc"] if jit else ["interpreter"]
    return results


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--jit", type=Path)
    parser.add_argument("--library-root", type=Path, default=Path("stdlib"))
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        print(json.dumps(verify(Path(tmp), args.compiler.resolve(strict=True), args.library_root,
                                args.jit and args.jit.resolve(strict=True)), indent=2))
