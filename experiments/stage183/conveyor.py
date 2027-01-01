"""Require a typed path with the same throughput, identity, state and pin effects as hand wiring."""
from contextlib import ExitStack
from copy import deepcopy
import json

from experiments.stage78lang import require
from experiments.stage92.mask.clients import edit
from .oracle import encoded
from .system import CHAIN, IMPORTS, capacity, design, invoke, json_result, replace, replay

PATH = "hand/conveyor.xum"


def reviewed(cmd, *, width=4):
    plan, = json_result(cmd, "wiring", "plan", "chain.json", *IMPORTS)["candidates"]
    lanes = plan["contract"]["payloads"]["types"]["lanes"]
    plan_fields = plan["payload"]["layout"]["fields"]
    require(lanes["shape"] == [2] and lanes["width"] == 2 * (width+8)
            and lanes["element_layout"] == plan["payload"]["layout"]
            and [(f["name"], f["width"], f["low"]) for f in plan_fields]
            == [("ticket", width, 8), ("charge", 8, 0)], lanes)
    result = json_result(cmd, *CHAIN)
    for key in ("steps", "estimate", "payload"):
        require(result["chain"][key] == plan[key], (key, result["chain"][key], plan[key]))
    keys = set(result["checked"])
    require(keys == set(plan["contract"]["checks"])
            and {"conveyor.dst.data", "conveyor.src.ready", "conveyor.grant",
                 "conveyor.cross_gate.clk_dst", "conveyor.staging.dst.ready",
                 "conveyor.choose.last", "conveyor.choose.src.data"} <= keys, keys)
    stages = [(s["name"], s["from"], s["to"], s["state_bits"]) for s in plan["steps"]]
    require(stages == [("choose", "tx", "tx", 3), ("staging", "tx", "tx", 3*width+31),
                       ("cross_gate", "tx", "rx", 2*width+25)], stages)
    bits = json_result(cmd, "resources", *design("net"))["estimate"]
    require(bits["state_bits"] == 80+5*width and bits["synchronizer_bits"] == 4, bits)
    defs = json_result(cmd, *design("net"), "--emit", "ir")["definitions"]

    def child(parent, name):
        return defs[parent["instances"][name]["definition"]]

    decks = child(defs["sorter"], "decks")
    for lane in ("scale_a", "scale_b"):
        driver = child(decks, lane)
        require(driver["parameters"]["NET"] and driver["signals"]["parcel"]["layout"] ==
                plan["payload"]["layout"], lane)
    path = child(decks, "path")
    require(path["signals"]["src_data"]["layout"] == lanes, "erased lanes")
    beat = plan["contract"]["payloads"]["types"]["beat"]
    require(path["signals"]["dst_data"]["layout"] == beat, "erased beat")
    for stage, depth, mode in (("staging", 2, "read_new"), ("cross_gate", 1, "read_disjoint")):
        unit = child(path, stage)
        memory, = unit["memories"].values()
        require(unit["type_parameters"]["T"] == beat and memory["width"] == width+9 and
                memory["depth"] == depth and memory["read"]["mode"] == mode, memory)
    return dict(stages=stages, controls=sorted(keys), bits=bits["state_bits"],
                chain_bits=plan["estimate"]["state_bits"], synchronizers=bits["synchronizer_bits"])


def emit(cmd):
    return invoke(cmd, "wiring", "emit", "chain.json", "chain", *IMPORTS)


def changed_field(case, cmd, engine, rows):
    # A fifth bit in the ticket, no change to the settlement branch or the charging rule.
    entries = deepcopy(rows)
    for row in entries:
        inp, observed = row["inputs"], row["expect"]
        for key in ("tag_a", "tag_b"):
            if inp[key]:
                inp[key] |= 16
        if observed["active"]:
            observed["ticket"] |= 16
    updated = json.loads((case / "chain.json").read_text())
    chain = updated["chain"]
    chain["max_state"] = 84
    chain["steps"][1]["max_state"] = 46
    chain["steps"][2]["max_state"] = 35
    with ExitStack() as revision:
        for name in ("sorter.xum", "dispatch.xum", "weigh.xum"):
            path = case / name
            text = path.read_text()
            for variable in ("tag_a", "tag_b", "ticket"):
                text = text.replace(variable + ": uint[4]", variable + ": uint[5]")
            revision.enter_context(replace(path, text))
        revision.enter_context(replace(case / "chain.json", json.dumps(updated)))
        require(not invoke(cmd, *CHAIN, code=1, error="E_WIRING"), "stale payload matched endpoint")
        require(not invoke(cmd, *design("net"), "--emit", "ir", code=1, error="E_TYPE"),
                "old bridge accepted wider ticket")
        revision.enter_context(replace(case / PATH, emit(cmd)))
        revision.enter_context(replace(case / "net.jsonl", encoded(entries)))
        usage = reviewed(cmd, width=5)
        trace = invoke(cmd, *design("net"), "--events", "net.jsonl", "--engine", engine)
        actual = list(map(json.loads, trace.splitlines()))
        require(actual.pop() == dict(events=len(rows), checked=len(rows), status="ok", engine=engine),
                "incomplete migration")
        for i, (record, row) in enumerate(zip(actual, entries, strict=True), 1):
            require(record == dict(event=i, after=row["expect"]), (i, record))
        require(actual[11]["after"]["ticket"] == 17, actual[11])
    return dict(first_ticket=17, state=usage, events=len(entries))


def reject(case, cmd, engine, rows):
    path = case / PATH
    source = path.read_text()
    wrong = edit(source, "array Lanes[2]: Parcel", "array Lanes[1, 2]: Parcel")
    with replace(path, wrong):
        require(not invoke(cmd, *design("net"), "--emit", "ir", code=1, error="E_TYPE"),
                "different axes accepted as equal")
    wrong = edit(source, "D = 2", "D = 1")
    with replace(path, wrong):
        require(not invoke(cmd, *CHAIN, code=1, error="conveyor.staging.D: expected 2, got 1"),
                "smaller queue passed contract")
        reduced = capacity(cmd, case, engine, 2)
    with replace(path, edit(source, "drive dst.valid = cross_gate.dst.valid",
                            "drive dst.valid = staging.dst.valid")):
        require(not invoke(cmd, *design("net"), "--emit", "ir", code=1, error="E_CDC"),
                "direct crossing was not rejected")
    site = case / "dispatch.xum"
    with replace(site, edit(site.read_text(), "drive at_end = item.last",
                            "drive at_end = path.dst.valid")):
        early = replay(cmd, engine, "net", rows, fault=("at_end", 0, 1))
    return dict(axis="E_TYPE", missing_slot=reduced, bypass="E_CDC", premature=early,
                changed_field=changed_field(case, cmd, engine, rows))
