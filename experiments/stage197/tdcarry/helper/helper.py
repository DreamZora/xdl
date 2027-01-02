"""Check actual low-bit consumers and only use previously calibrated switch fields."""
from collections import defaultdict
import json
from pathlib import Path
import sys
import tomllib

import conductors
from frames import check
import gaps
import learn
from tiles import split
from trees import edges, endpoints


def branches(text, profiles, locate, report):
    _, _, nets = endpoints(text, True)
    pairs = [(src.replace(".", "_", 1), dst.replace(".", "_", 1))
             for src, dst in edges(nets["count[0]"])]
    drivers = {dst:src for src, dst in pairs}
    check(len(drivers) == len(pairs), "repeated destination")
    origin = "x3y2_q1"
    check(drivers[origin] == "x3y2_slice[0].q[1]", "source pin")
    incoming = defaultdict(list)
    present = set()
    with Path("/full.dmp").open() as stream:
        for line in stream:
            wire, sep, raw = line.partition(":")
            if not sep or not wire.startswith("x"):
                continue
            if wire in drivers or wire in drivers.values():
                present.add(wire)
            for dst in raw.split():
                if dst in drivers:
                    incoming[dst].append(wire)
    fields = {}
    for label, end, count in (("seed","x3y1_slice[2].b[0]",2), ("helper","x3y2_slice[0].d[1]",3)):
        trail = report[label] = []
        dst = drivers[end]
        while dst != origin:
            check(dst not in fields, "ambiguous route")
            x, y, key = split(dst)
            src = drivers[dst]
            sx, sy, terminal = split(src)
            rows = profiles.get(key, {})
            code = rows.get((sx-x, sy-y, terminal))
            possible = conductors.possible(src, set(drivers), present, incoming[dst])
            item = dict(predecessors=len(possible), codes=len(rows),
                        matches=sum(value == code for value in rows.values()), bits=len(code or {}))
            trail.append(item)
            check(len(possible) == 1, "unresolved source")
            check(code and any(code.values()) and item["matches"] == 1, "unknown or ambiguous code")
            base = locate(f"x{x}y{y}z0")[0]
            fields[dst] = possible[0], {base+p:v for p,v in (code or {}).items()}
            dst = possible[0]
        check(len(trail) == count, "path length")
    return fields


def new_bits(fields):
    return {p:v for dst, (_, writes) in fields.items() if dst not in ("x3y1_b4", "x3y2_s1beg0")
            for p, v in writes.items()}


def attach(table, fields, helper_rows, *, split_first, blocked=False, clash=False):
    """Adding a second physical sink does not add a new arithmetic operation."""
    sites = {s["name"]:s for s in table["sites"]}
    stage = sites["segment0"]
    check(stage["resources"] == ["segment0", "helper"], "prior claim")
    check(stage["pins"]["data0"] == "x3y1_b4" and stage["pins"]["sum0"] == "d0", "seed")
    check(set(helper_rows) == {w["bit"] for w in stage["writes"] if w["bit"] in helper_rows},
          "missing auxiliary settings")
    existing = {w["bit"] for s in table["sites"]+table["switches"] for w in s.get("writes", [])}
    existing.update(table["modes"]["ten"]["nodes"][0]["offsets"])
    added = new_bits(fields)
    check(len(added) == 32 and existing.isdisjoint(added), "route overlap")
    check(len(helper_rows) == 16 and len(set(helper_rows)) == 16, "auxiliary size")
    stage["writes"] = [w for w in stage["writes"] if w["bit"] not in helper_rows]
    check(len(stage["writes"]) == 64, "segment table count")
    if not blocked:
        stage["resources"].remove("helper")
    table["modes"]["helper"] = dict(role="fixed", inputs=["d"], output="f", truth="10")
    settings = [dict(bit=p, value=i<8) for i,p in enumerate(helper_rows)]
    table["sites"].append(dict(name="helper", mode="helper", x=3, y=2, resources=["helper"],
                               pins=dict(d="x3y2_d1", f="d0"), writes=settings))
    if clash:
        stage["writes"].append(dict(bit=helper_rows[0], value=False))
    if split_first:
        mode = table["modes"]["segment0"]
        check(mode.pop("initial") and mode["a"].pop(0) == "data0" and mode["sum"].pop(0) == "sum0",
              "low operand")
        mode["carry_in"] = "data0"
        del stage["pins"]["sum0"]
    else:
        # This unused logical port has no sink and no outgoing switch.
        stage["pins"]["sum0"] = "unused_low_sum"
        table["wires"].append("unused_low_sum")
    for i, (dst, (src, writes)) in enumerate(sorted(fields.items())):
        source = "q0" if src == "x3y2_q1" else src
        settings = [dict(bit=p, value=bool(v)) for p,v in sorted(writes.items())]
        if dst in ("x3y1_b4", "x3y2_s1beg0"):
            link, = [s for s in table["switches"] if s["from"] == source and s["to"] == dst]
            check(link["writes"] == settings, "changed seed branch")
            continue
        check(dst not in table["wires"], "shared wire")
        table["wires"].append(dst)
        table["switches"].append({"name":f"hop_aux{i}", "from":source, "to":dst, "writes":settings})
    table["revision"] = "seed-split" if split_first else "seed-explicit"
    return added


def prepare(fields, locate, report):
    from model import toml
    from copy import deepcopy
    original = tomllib.loads(Path("/prior/device.toml").read_text())
    calibrated = json.loads(Path("/fields.json").read_bytes())
    shift = locate("x3y2z0")[0]-locate("x1y56z0")[0]
    helper_rows = [p+shift for p in calibrated["z0_F1"]]
    for label in ("device", "split", "busy", "opposed"):
        table = deepcopy(original)
        added = attach(table, fields, helper_rows, split_first=label=="split",
                       blocked=label=="busy", clash=label=="opposed")
        with Path("/out", label+".toml").open("x") as dst:
            for k, item in table.items():
                print(k+"="+toml(item), file=dst)
    board = json.loads(Path("/prior/base.json").read_bytes())
    for label, target in (("no_seed","x3y1_b4"), ("no_helper","x3y2_d1")):
        missing = [s["name"] for s in table["switches"] if s["to"] == target]
        check(missing, "missing off-switch")
        disabled = board.get("disabled_switches", []) + missing
        with Path("/out", label+".json").open("x") as stream:
            json.dump(dict(board, disabled_switches=disabled), stream)
    report.update(new=len(added), asserted=sum(added.values()), prior=2927)


def run(report):
    text = Path("/divider.pnl").read_text()
    profiles, locate = gaps.install()
    learn.extend(profiles)
    fields = branches(text, profiles, locate, report)
    if sys.argv[1] == "prepare":
        prepare(fields, locate, report)
    if sys.argv[1] == "compare":
        from compare import verify
        verify(fields, text, profiles, locate, report)


if __name__ == "__main__":
    summary = {}
    try:
        run(summary)
    finally:
        print(json.dumps(summary, indent=2))
