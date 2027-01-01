"""Keep a blocked offer alive, then feed a full crossing from its own receipts."""
import json
from pathlib import Path

from experiments.stage78lang import require
from experiments.stage92.mask.clients import edit
from experiments.stage141events.__main__ import expected
from .oracle import EMPTY, OUTPUTS, Ledger, Parcel, encoded
from .system import artifacts, design, invoke, json_result, replace

SCRIPT = ("--test", "feedback.xumb")
PLAN = ("--plan", "feedback.toml")
MASSES = {11: 222, 1: 201, 2: 17, 3: 81, 4: 41}


def calendar():
    """Solve the two wait conditions in advance, independently of the executed plan."""
    ledger = Ledger(net=False)
    cold = dict.fromkeys(OUTPUTS) | dict(grant=0, ready=0)
    offers = {2: 11, 18: 1, 20: 2, 22: 3}
    accepted, delivered, rows = [], [], []
    for t in range(110):
        tx = t % 2
        rx = int(t % 4 == 1 and not 4 <= t < 8)
        reset = int(t < 2 or 8 <= t < 10)
        ticket = 4 if 24 <= t < 48 else offers.get(t - t % 2)
        item = Parcel(ticket, MASSES[ticket], 0, int(ticket in (11, 4))) if ticket else None
        lanes = [item, None]
        before = cold if t < 2 else ledger.pins(lanes)
        take = rows[-1]["after"]["active"] if t >= 38 else 0
        parcel = item or EMPTY
        pins = dict(belt_clk=tx, gate_clk=rx, belt_rst=reset, gate_rst=reset, take=take,
                    valid=int(bool(ticket)), last=parcel.last, tag_a=parcel.ticket,
                    mass_a=parcel.mass, tare_a=0, tag_b=0, mass_b=0, tare_b=0)
        if tx and rx and reset:
            ledger = Ledger(net=False)
        elif not reset:
            if tx and before["ready"]:
                accepted.append((t, ticket))
            if rx and take and before["active"]:
                delivered.append((t, before["ticket"]))
            ledger.step(lanes, tx, rx, take, before)
        # Waiting on the two edges skips 20 and 46 declared ticks respectively.
        source = t + 1 + (20 if t >= 48 else 0) + (46 if t >= 102 else 0)
        rows.append(dict(tick=t, step=t+1, source_step=source, inputs=pins, before=before,
                         after=ledger.pins(lanes) if t else cold))
    require(accepted == [(3, 11), (19, 1), (21, 2), (23, 3), (47, 4)], accepted)
    require(delivered == [(41, 1), (61, 2), (81, 3), (101, 4)], delivered)
    require(ledger.published == [201] and ledger.audited == 1, rows[-1])
    return rows


def compare(cmd, case, engine, report):
    reference = calendar()
    require(report["steps"] == 110 and report["first"] is None, report["first"])
    for row, want in zip(report["trace"], reference, strict=True):
        require(row == want, (engine, row, want))
    totals = dict(accepted=5, delivered=4, cancelled=1, pending=0)
    require(report["scores"] == dict(ordered=totals, tagged=totals), report["scores"])
    require(report["checks"] == [1, 0, 0, 0, 8, 0, 0, 0, 7, 0, 0, 1, 1], report["checks"])
    require(report["crosses"] == dict(receipt=[
        dict(values=[0, 0], hits=20, first=14),
        dict(values=[1, 0], hits=1, first=38),
        dict(values=[1, 1], hits=4, first=42),
    ]), report["crosses"])

    rows = [dict(inputs=r["inputs"], expect=r["after"]) for r in reference]
    (case / "feedback.jsonl").write_text(encoded(rows))
    result = invoke(cmd, *design("gross"), "--events", "feedback.jsonl", "--engine", engine)
    for actual, target in zip(map(json.loads, result.splitlines()), expected(rows, engine), strict=True):
        require(actual == target, (actual, target))


def counterexample(run, case):
    dispatch = case / "dispatch.xum"
    fault = edit(dispatch.read_text(), "drive ticket = item.data.ticket",
                 "drive ticket = item.data.ticket == 2 ? 10 : item.data.ticket")
    saved = case / "shrunk.json"
    replay = ("--replay", saved.name)
    with replace(dispatch, fault):
        original = run("failed", "--shrink")
        first = original["first"]
        require(first == dict(kind="mismatch", score="ordered", phase=11, tick=61,
                              step=62, source_step=82, accepted_at=22,
                              expected=[2, 17], actual=[10, 17]), first)
        reduced = original["reduced"]
        require(reduced["cuts"] and reduced["steps"] < original["steps"], reduced["first"])
        for key in first.keys() - {"step", "tick"}:
            require(first[key] == reduced["first"][key], (key, reduced["first"]))
        trace = reduced["trace"]
        require(len(trace) == reduced["steps"] and trace[-1]["source_step"] == 82, trace[-1])
        for previous, row in zip(trace, trace[1:]):
            if row["source_step"] >= 39:
                require(row["inputs"]["take"] == previous["after"]["active"], row)
        saved.write_text(json.dumps(original))
        require(run("failed", *replay, plan=True) == original | {"reproduced": True}, "replay")
        with replace(saved, json.dumps(original | {"steps": 61})):
            run("error", *replay)
    run("error", *replay)
    return dict(first=first, reduced=reduced["first"], cuts=reduced["cuts"])


def negatives(run, case):
    source = case / "feedback.xumb"
    script = source.read_text()

    def variant(text, status="failed"):
        with replace(source, text):
            return run(status)

    conflict = edit(script, "stop gate_clk", "stop gate_clk drive valid = 1")
    require("duplicate drive for valid" in variant(conflict, "error")["error"], "shared driver")
    unknown = variant(edit(script, "expect after.active == 0\n}", "expect before.active == 0\n}"),
                      "unknown")["first"]
    require((unknown["tick"], unknown["diagnostic"]) == (1, "before.active"), unknown)
    bins = variant(edit(script, "(1, 0), (1, 1)", "(1, 0), (1, 1), (0, 1)"), "uncovered")
    require(bins["crosses"]["receipt"][-1] == dict(values=[0, 1], hits=0, first=None), bins["crosses"])
    short = script[:script.index("phase 14 {")] + script[script.index("score ordered {"):]
    short = edit(short, short[short.index("driver finish {"):short.index("// Stop")], "")
    pending = variant(short, "incomplete")["scores"]
    for board in pending.values():
        require(board == dict(accepted=4, cancelled=1, delivered=0, pending=3), board)

    stopped = edit(script, "phase 14 {", "phase 60 { stop gate_clk")
    late = variant(stopped)["first"]
    require((late["kind"], late["tick"], late["accepted_at"], late["expected"]) ==
            ("timeout", 79, 20, [1, 201]), late)
    repeated = variant(edit(script, "tag_a = 2 drive mass_a = 17", "tag_a = 1 drive mass_a = 17"))["first"]
    require((repeated["kind"], repeated["tick"], repeated["score"], repeated["actual"]) ==
            ("duplicate_id", 21, "tagged", [1, 17]), repeated)
    phase = variant(script.replace("(before.ticket, before.amount)", "(after.ticket, after.amount)"))["first"]
    require((phase["kind"], phase["tick"], phase["actual"]) == ("mismatch", 41, [0, 0]), phase)

    dispatch = case / "dispatch.xum"
    original = dispatch.read_text()
    # Hide the tail externally. The producer accepted it, but nobody can retire it.
    with replace(dispatch, edit(original, "drive active = path.dst.valid",
                                "drive active = path.dst.valid & !item.last")):
        missing = run("failed")["first"]
        require((missing["kind"], missing["tick"], missing["accepted_at"], missing["expected"]) ==
                ("timeout", 107, 48, [4, 41]), missing)
    # Duplicate a real completed receipt instead of just duplicating the offered tag.
    replay = edit(original, "drive ticket = item.data.ticket",
                  "drive ticket = item.data.ticket == 2 ? 1 : item.data.ticket")
    replay = edit(replay, "drive amount = item.data.charge",
                  "drive amount = item.data.ticket == 2 ? 201 : item.data.charge")
    with replace(dispatch, replay):
        duplicate = variant(edit(script, "order fifo", "order id"))["first"]
        require((duplicate["kind"], duplicate["tick"], duplicate["expected"], duplicate["actual"]) ==
                ("mismatch", 61, [2, 17], [1, 201]), duplicate)
    return dict(conflict="E_BENCH", unknown=unknown, uncovered=bins["crosses"]["receipt"][-1],
                pending=pending, stopped=late, duplicate_id=repeated, phase=phase,
                missing=missing, duplicate=duplicate)


def check(cmd: list[str], case: Path, engine: str) -> dict:
    def run(status="sampled", *extra, plan=False):
        codes = dict(sampled=0, failed=1, error=2, uncovered=3, incomplete=3, unknown=5)
        code = 0 if status == "failed" and "--replay" in extra else codes[status]
        report = json_result(cmd, "bench", *design("gross"), "--engine", engine,
                             *(PLAN if plan else SCRIPT), *extra, code=code)
        require(report["status"] == status, (status, report.get("first")))
        if code == 2:
            require("E_BENCH" in report["error"], report)
        else:
            require((report["format"], report["engine"], report["seed"]) ==
                    ("xumi-bench-v2", engine, 183), report["first"])
        return report

    baseline = artifacts(cmd, "gross")
    good = run()
    require(good == run(plan=True), "test and plan diverged")
    compare(cmd, case, engine, good)
    failures = negatives(run, case)
    witness = counterexample(run, case)
    require(run() == good, "receipt recovery")
    script = case / "feedback.xumb"
    with replace(script, edit(script.read_text(), "seed 183", "seed 184")):
        require(artifacts(cmd, "gross") == baseline, "test changed hardware")
    return dict(engine=engine, ticks=good["steps"], scores=good["scores"], crosses=good["crosses"],
                checks=good["checks"], failures=failures, witness=witness)
