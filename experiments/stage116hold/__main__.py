"""Independent measurement pipeline and paired two-way routing edits."""
from experiments.holdout import submitted
import argparse
from collections import deque
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from experiments.baselines.runner import FORMATS, hardware
from experiments.stage6a.oracle import vectors_text, verify_trace
from experiments.stage7a.runner import check_hierarchy
from experiments.stage13.cases import Case
from experiments.stage13.hardware import logic
from experiments.stage39c import require
from experiments.stage96.runner import equal, session
from .oracle import WIDTHS, FAULTS, meter, router

HERE = Path(__file__).resolve().parent


def measurement(width):
    inputs = dict(clk=1, rst=1, feed_valid=1, feed_label=3, feed_value=width, feed_bias=width,
                  view_ready=1, view_alarm=1)
    outputs = dict(feed_ready=1, feed_alarm=1, view_valid=1, view_label=3,
                   view_value=width, view_bias=width)
    vectors = [(r["inputs"], r["expect"], r.get("before", r["expect"])) for r in meter(width)]
    return Case("meter", dict(W=width), inputs, outputs, vectors, 2 * (4 + 2 * width))


def ledger(case):
    """Check the independent slot oracle also agrees with a transaction queue."""
    pending = deque()
    accepted = blocked = delivered = cancelled = 0
    for pins, _, before in case.vectors:
        if pins["rst"]:
            cancelled += len(pending)
            pending.clear()
            continue
        if before["view_valid"] and pins["view_ready"]:
            take = (before["view_label"], before["view_value"], before["view_bias"])
            equal(take, pending.popleft(), "out-of-order transfer")
            delivered += 1
        if pins["feed_valid"]:
            if before["feed_ready"]:
                pending.append((pins["feed_label"], pins["feed_value"], pins["feed_bias"]))
                accepted += 1
            else:
                blocked += 1
    require(not pending and accepted == delivered + cancelled, "drain")
    return dict(accepted=accepted, delivered=delivered, cancelled=cancelled, blocked=blocked)


def edit_case():
    inputs = dict(red_valid=1, red_marker=1, red_code=4, blue_valid=1, blue_marker=1, blue_code=4,
                  main_ack=1, main_reject=1, spare_ack=1, spare_reject=1)
    outputs = dict(red_ack=1, red_reject=1, blue_ack=1, blue_reject=1,
                   main_valid=1, main_marker=1, main_code=4, spare_valid=1, spare_marker=1, spare_code=4)
    return Case("router", {}, inputs, outputs, [(r["inputs"], r["expect"]) for r in router()])


def run_case(exe, case, source):
    temporal = case.name == "meter"
    with TemporaryDirectory(prefix="bus-check-") as tmp:
        work = Path(tmp)
        top = case.name + ".xum"
        (work / top).write_text(source)
        if temporal:
            leaf = "row.xum"
            symbol = "row$W$" + str(case.params["W"])
            links = {"first": symbol, "last": symbol}
            child = (HERE / "meter" / leaf).read_text()
        else:
            leaf, symbol = "code_swap.xum", "code_swap"
            links = {"swapper": symbol}
            child = (HERE / "edit" / leaf).read_text()
        graph = {case.name: links, symbol: {}}
        (work / leaf).write_text(child)
        (work / "rows.jsonl").write_text(vectors_text(case))
        req = dict(version=1, top=top, libs=[leaf], params=case.params,
                   emit=["signature", *FORMATS, "netmap"], sim="rows.jsonl")
        cold, hot = session(work, exe, [req, req])
        for reply in (cold, hot):
            require(reply["ok"], reply.get("diagnostic"))
            verify_trace(case, "\n".join(map(json.dumps, reply["trace"])))
        equal(hot["artifacts"], cold["artifacts"], "artifact reuse")
        equal([cold["plan_reused"], hot["plan_reused"], hot["rebuilt"]], [False, True, []], "hot")
        art = cold["artifacts"]
        check_hierarchy(art["netmap"]["definitions"], graph)
        signatures = art["signature"]
        expected_roles = ("feed", "red", "blue")
        for pin, item in signatures["interface_pins"].items():
            endpoint, field = pin.split("_", 1)
            equal(item["role"], "sink" if endpoint in expected_roles else "source", pin)
            equal(item["path"], endpoint + "." + field, pin)
        equal(set(signatures["interface_pins"]), set(case.inputs | case.outputs) - {"clk", "rst"}, "groups")
        for side, signals in (("inputs", case.inputs), ("outputs", case.outputs)):
            pins = art["signature"][side]
            equal({n: p["width"] for n, p in pins.items()}, signals, side)
            for name in signals:
                if name.endswith(("_bias", "_value")):
                    equal(pins[name]["type"], f"sint[{case.params['W']}]", name)
        costs = {}
        for fmt in FORMATS:
            hardware(work, SimpleNamespace(GRAPH=graph), case, fmt, art[fmt], None, case.state_bits)
            module = json.loads((work / "mapped.json").read_text())["modules"][case.name]
            costs[fmt] = logic(module)
        return dict(samples=len(case.vectors), paths=art["netmap"]["paths"], costs=costs)


def diagnostics(exe, source):
    leaf = "row.xum"
    case = measurement(5)
    child = (HERE / "meter" / leaf).read_text()
    pairs = {
        "reverse": (source.replace("feed -> first.a", "first.a -> feed"), child),
        "missing": (source.replace("connect last.b -> view", ""), child),
        "duplicate": (source.replace("connect feed -> first.a",
                                     "connect feed -> first.a\n        connect feed -> first.a"), child),
        "signedness": (source.replace("out value: sint", "out value: uint"), child),
        "swap_payload": (source, child.replace("a.value", "a.temp").replace("a.bias", "a.value")
                                      .replace("a.temp", "a.bias")),
        "swap_return": (source, child.replace("drive a.alarm = b.alarm", "drive a.alarm = b.ready")),
    }
    equal(tuple(pairs), FAULTS, "fault inventory")
    static = {"reverse": "E_INTERFACE", "missing": "E_PORT", "duplicate": "E_DUP", "signedness": "E_TYPE"}
    first = {"swap_payload": (3, "view_value", 12, 13), "swap_return": (1, "feed_alarm", 0, 1)}
    details = {}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "meter.xum").write_text(source)
        (work / leaf).write_text(child)
        (work / "rows.jsonl").write_text(vectors_text(case))
        good = dict(version=1, top="meter.xum", libs=[leaf], sim="rows.jsonl", emit=[*FORMATS])
        for name, (bad, other) in pairs.items():
            require((bad, other) != (source, child), name)
            broken = good | {"overlays": {str(work / "meter.xum"): bad, str(work / leaf): other}}
            if name == "swap_payload":
                # The same source is used twice. Two swaps undo each other,
                # so keep that initially invisible mutation as a control.
                masked, = session(work, exe, [broken])
                require(masked["ok"], masked.get("diagnostic"))
                verify_trace(case, "\n".join(map(json.dumps, masked["trace"])))
                details["two_swaps"] = dict(samples=len(case.vectors), identical_trace=True)
                (work / "changed.xum").write_text(other.replace("module row", "module changed"))
                first_only = source.replace("first = row", "first = changed")
                broken = good | {"libs": [leaf, "changed.xum"],
                                 "overlays": {str(work / "meter.xum"): first_only}}
            ref, error, restored = session(work, exe, [good, broken, good])
            equal([r["ok"] for r in (ref, error, restored)], [True, False, True], name)
            equal(restored["artifacts"], ref["artifacts"], name)
            verify_trace(case, "\n".join(map(json.dumps, restored["trace"])))
            diagnostic = error["diagnostic"]
            equal(diagnostic["code"], static.get(name, "E_MISMATCH"), name)
            require(diagnostic["primary"]["file"] == "meter.xum", diagnostic)
            if name in first:
                event = diagnostic["event"]
                equal(event["phase"], "after", name)
                equal((event["index"], event["signal"], event["expected"], event["actual"]), first[name], name)
            baseline, = session(work, exe, [broken])
            equal(baseline["diagnostic"], diagnostic, "cold diagnosis")
            details[name] = diagnostic
    return details


def score(exe, arm):
    base = (HERE / "edit" / "router.xum").read_text()
    unchanged = base[:base.index("    drive main.code")]
    records = []
    for n, draft in enumerate(sorted((submitted(HERE / "answers") / arm).iterdir()), 1):
        equal(draft.name, str(n), "draft sequence")
        source = (draft / "router.xum").read_text()
        edits = SequenceMatcher(None, base.splitlines(), source.splitlines()).get_opcodes()
        additions = sum(d - c for op, a, b, c, d in edits if op != "equal")
        deleted = sum(b - a for op, a, b, c, d in edits if op != "equal")
        elapsed = int((draft / "end").read_text()) - int((draft / "start").read_text())
        body = re.sub(r"//[^\n]*", "", source[len(unchanged):])
        outside = not source.startswith(unchanged) or bool(re.search(r"\b(reg|sync)\b", body))
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "router.xum").write_text(source)
            (work / "code_swap.xum").write_bytes((HERE / "edit" / "code_swap.xum").read_bytes())
            reply, = session(work, exe, [dict(version=1, top="router.xum", libs=["code_swap.xum"], emit=["ir"])])
        records.append(dict(added=additions, removed=deleted, elapsed_ns=elapsed, outside=outside,
                            diagnostic=reply.get("diagnostic")))
        if n > 1:
            require(records[-2]["diagnostic"], "repair after acceptance")
    require(0 < len(records) <= 3, "draft count")
    require(all(r["elapsed_ns"] >= 0 for r in records), "negative time")
    require(sum(r["elapsed_ns"] for r in records) <= 900_000_000_000, "time")
    require(not records[-1]["outside"], "scope")
    require(len(re.findall(r"\bconnect\b", body)) == (3 if arm == "group" else 0), "connection form")
    return dict(drafts=records, result=run_case(exe, edit_case(), source))


def check(exe):
    sources = {arm: (HERE / "meter" / f"{arm}.xum").read_text() for arm in ("plain", "group")}
    report = {}
    for width in WIDTHS:
        case = measurement(width)
        arms = {arm: run_case(exe, case, source) for arm, source in sources.items()}
        equal(arms["plain"], arms["group"], "meter hardware")
        report[str(width)] = dict(ledger=ledger(case), results=arms)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "router.xum").write_bytes((HERE / "edit/router.xum").read_bytes())
        (work / "rows.jsonl").write_text(vectors_text(edit_case()))
        before, = session(work, exe, [dict(version=1, top="router.xum", sim="rows.jsonl")])
        equal(before["diagnostic"]["code"], "E_MISMATCH", "starter should not pass new edit")
    edits = {arm: score(exe, arm) for arm in ("group", "plain")}
    equal(edits["group"]["result"], edits["plain"]["result"], "router hardware")
    return dict(meter=report, faults=diagnostics(exe, sources["group"]),
                starter=before["diagnostic"], edits=edits)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    result = check(parser.parse_args().compiler.resolve(strict=True))
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
