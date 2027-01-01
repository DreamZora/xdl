"""Review a crossed draft and a shared leaf edit, with and without resident plan reuse."""
from collections import Counter
from copy import deepcopy
import json

from experiments.stage78lang import require
from experiments.stage92.mask.clients import edit
from experiments.stage141events.__main__ import expected
from .oracle import encoded
from .system import SANDBOX, design, json_result, request, session


def ownership(cmd):
    report = json_result(cmd, "wiring", "check", "ownership.json", *design("net", dispatch=True))
    require(set(report["checked"]) == {"dispatch.scale_a.tare", "dispatch.scale_b.tare"}, report)


def context(case, cmd, swapped):
    ownership(cmd)
    focus = "sorter.decks.scale_a.tare"
    query = ["assist", "xumi.toml", "--context", "--path", focus, "--config"]
    drafts = case / "previews"
    drafts.mkdir()
    existing = (case / "dispatch.xum").read_text()
    # Reuse the existing dispatch ownership rule under the actual instance path.
    spec = json.loads((case / "ownership.json").read_text())
    wiring = {key.replace("dispatch.", "sorter.decks."): rule for key, rule in spec["checks"].items()}
    (drafts / "origins.json").write_text(json.dumps(dict(top="sorter", checks=wiring)))
    (drafts / "net.json").write_text(json.dumps(dict(
        tests=[dict(name="shipments", events="../net.jsonl")], wiring="origins.json")))
    snapshots = {}
    for config in ("gross", "net"):
        brief = json_result(cmd, *query, config)
        context = brief["context"]
        plan = json_result(cmd, "project", "xumi.toml", "--config", config, "--plan")
        require(brief["project"]["identity"] == plan["identity"], brief["project"])
        require(context["view"] == "baseline" and context["format"] == "xumi-edit-context-v1"
                and context["signals"][focus]["width"] == 8
                and context["signals"][focus]["data"] == ["sorter.decks.tare_a"], context["signals"][focus])
        require(context["impact"]["shared_signals"] == [focus, "sorter.decks.scale_b.tare"]
                and context["impact"]["basis"] == "static_memory_incomplete", context["impact"])
        calls = {inst["path"]: inst for inst in context["instances"]}
        require(len(calls) == context["instance_count"] == 11, sorted(calls))
        lanes = [calls["sorter.decks.scale_" + name] for name in "ab"]
        require(lanes[0]["definition"] == lanes[1]["definition"] and
                lanes[0]["call"]["line"] != lanes[1]["call"]["line"]
                and all(item["parameters"]["NET"] == (config == "net") for item in lanes), lanes)
        snapshots[config] = dict(snapshot=brief["snapshot"], bytes=context["source_bytes"],
                                 parameters=lanes[0]["parameters"], impact=context["impact"])
    require(snapshots["net"]["snapshot"] != snapshots["gross"]["snapshot"], snapshots)
    review = [*query, "net", "--review", "previews/net.json"]
    base = json_result(cmd, *review)
    require(base["review"]["status"] == "context" and not base["review"]["context"]["first"],
            base["review"])
    (drafts / "base.json").write_text(json.dumps(base))

    def draft(name, source, code):
        (drafts / name).write_text(source)
        return json_result(cmd, *review, "--baseline", "previews/base.json",
                           "--replace", f"dispatch.xum=previews/{name}", "--full", code=code)

    wrong = draft("crossed.xum", swapped, 1)
    live = wrong["context"]
    result = wrong["review"]
    require(live["view"] == "draft" and live["signals"][focus]["data"] == ["sorter.decks.tare_b"],
            live["signals"][focus])
    require(result["status"] == "rejected" and result["wiring"]["status"] == "failed"
            and result["wiring"]["diagnostic"]["code"] == "E_WIRING"
            and focus in result["wiring"]["diagnostic"]["message"], result["wiring"])
    first = result["context"]["first"]
    require((first["test"], first["index"], first["phase"], first["signal"], first["expected"],
             first["actual"]) == ("shipments", 12, "after", "amount", 52, 58), first)
    broken = draft("broken.xum", edit(existing, "tare = tare_a", "tare = ghost"), 2)
    require(broken["diagnostic"]["code"] == "E_NAME" and "context" not in broken, broken.get("diagnostic"))
    repaired = draft("fixed.xum", existing, 0)
    final = repaired["review"]
    require(final["status"] == "checked" and final["wiring"]["checked"] == 2
            and final["selection"]["selected"] == ["shipments"]
            and final["tests"]["shipments"]["checked"] == 376 and not final["context"]["first"]
            and repaired["context"]["signals"][focus]["data"] == ["sorter.decks.tare_a"], final)
    require((case / "dispatch.xum").read_text() == existing, "draft escaped into sources")
    ownership(cmd)
    return dict(contexts=snapshots, first=first, origin=result["wiring"]["diagnostic"],
                bad_name="E_NAME", restored=final["tests"]["shipments"])


def incremental(case, cmd, engine, rows):
    # A single leaf changes actual receipts, not the peaks nor the queue schedule.
    updated = deepcopy(rows)
    for row in updated:
        pins = row["expect"]
        if pins["count"] is not None:
            pins["count"] = pins["count"] * 3 % 16
    alternate = rows + [rows[-2], rows[-1]]
    # An older assembly must not advance its audit count on the extra, idle edge.
    (case / "count3.jsonl").write_text(encoded(updated))
    (case / "idle.jsonl").write_text(encoded(alternate))
    source = (case / "audit.xum").read_text()
    alternate_leaf = edit(source, "total +% 1", "total +% 3")
    changed = {SANDBOX + "/audit.xum": alternate_leaf}
    clean = request("net", engine)
    moves = [
        ("base", clean, rows),
        ("inputs", clean | dict(events="idle.jsonl"), alternate),
        ("leaf", clean | dict(overlays=changed, events="count3.jsonl"), updated),
        ("fault", clean | dict(overlays=changed), rows),
        ("undo", clean, rows),
    ]
    paths = json_result(cmd, *design("net"), "--emit", "map")["paths"]
    calls = dict(Counter(paths.values()))
    require(sum(calls.values()) == 11 and len(calls) == 10
            and calls[paths["sorter.decks.scale_a"]] == 2, paths)
    independent = {definition for name, definition in paths.items() if name.startswith(
        ("sorter.decks", "sorter.report"))}
    jobs = [job for _, job, _ in moves]
    resident = session(cmd, [job | dict(incremental=True) for job in jobs], code=1)
    original = session(cmd, [job | dict(edit_history=True) for job in jobs], code=1)
    verdicts = {}
    for (step, job, target), warm, old in zip(moves, resident, original, strict=True):
        fault = step == "fault"
        cold, = session(cmd, [job], code=int(fault))
        for field in ("ok", "trace", "diagnostic", "notices"):
            require(warm.get(field) == cold.get(field) == old.get(field), (step, field))
        reference = expected(target, engine)
        require(warm["ok"] is not fault and warm["trace"] == (reference[:35] if fault else reference),
                (step, warm.get("diagnostic")))
        if fault:
            failure = warm["diagnostic"]["event"]
            require(failure == dict(kind="event", index=36, phase="after", signal="count",
                                    expected=1, actual=3, inputs=rows[35]["inputs"]), failure)
            verdicts[step] = failure
            continue
        fragments = warm["edit"]["fragments"]
        new, reused = fragments["compiled"], fragments["reused"]
        require(fragments["instances"] == calls and Counter(new+reused) == Counter(calls.keys()), fragments)
        linked = step in ("base", "leaf")
        jit = ("compiled" if linked else "reused") if engine == "orc" else "not_requested"
        require(fragments["linked"] is linked and fragments["jit"] == jit, (step, fragments))
        if step == "base":
            require(not reused and not warm["plan_reused"], fragments)
        elif step == "leaf":
            require(paths["sorter.ledger"] in new and independent.issubset(reused)
                    and not warm["plan_reused"], fragments)
        else:
            label = "current" if step == "inputs" else "undo"
            require(not new and warm["plan_reused"] and warm["edit"]["plan"] == label,
                    (step, fragments))
        verdicts[step] = dict(events=len(target), plan=warm["edit"]["plan"], fragments=fragments,
                              last_count=warm["trace"][-2]["after"]["count"])
    return verdicts
