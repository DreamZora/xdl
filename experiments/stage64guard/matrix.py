"""Run the protocol check against files from the three mapped playback views."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from xumi_tools.coverage import decode, require
from ..stage64flow.reset import stimulus
from ..stage64map.reset import expected
from . import HERE, Violation, bind, inspect


def probes():
    for count in (1, 2):
        for side in ("both", "tx", "rx"):
            yield count, side, f"{side}-{count}.jsonl"


def short(count, side, data, physical):
    raw = list(stimulus(count, side))
    inputs = b"".join((json.dumps(dict(inputs=r))+"\n").encode() for r in raw)
    require(sha256(inputs).hexdigest() == physical["sha256"], "wrong input probe")
    phantom = physical["phantom_delivery"] is not None
    require(phantom == (side != "both" and count == 1), "unexpected physical transfer")
    rows = data.splitlines(keepends=True)
    require(len(rows) == physical["events"] == len(raw), "incomplete probe")
    for n, (i, encoded) in enumerate(zip(raw, rows, strict=True), 1):
        outputs = expected((n+1)//3-1, count, side, phantom)
        require(decode(encoded) == dict(inputs=i, expect=outputs), f"changed reset vector {n}")
    try:
        stats = inspect(rows)
    except Violation as exc:
        require(side != "both" and exc.code == "E_UNPAIRED" and exc.event == 30*count+4,
                f"unexpected reset violation: {exc}")
        verdict = dict(status="failed", event=exc.event, code=exc.code)
    else:
        require(side == "both" and stats["accepted"] == stats["delivered"] == count,
                "unexpected reset acceptance")
        verdict = dict(status="passed")
    return dict(verdict, events=len(raw), vectors=sha256(data).hexdigest(),
                phantom_delivery=physical["phantom_delivery"])


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for key in ("flow", "map", "out"):
        cli.add_argument("--"+key, type=Path, required=True)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    with (args.flow/"vectors.jsonl").open("rb") as rows:
        stats = inspect(rows)
    mapping = decode((args.map/"results.json").read_bytes())
    physical = decode((args.map/"reset.json").read_bytes())
    require(len(mapping["views"]) == 3 and set(mapping["views"]) == set(mapping["libraries"]),
            "missing mapped view")
    views = {}
    probes_checked = None
    for corner, view in mapping["views"].items():
        path = args.map/corner
        report = decode((path/"replay.json").read_bytes())
        views[corner] = bind(stats, report)
        require(views[corner] == view["inputs"], "wrong mapped artifacts")
        results = {}
        for count, side, name in probes():
            case = physical[name]
            # Use the full sequence which actually matched the netlist on a bad reset.
            file = name.replace(".jsonl", "-phantom.jsonl") if case["phantom_delivery"] else name
            results[name] = short(count, side, (path/"resets"/file).read_bytes(), case)
        require(probes_checked is None or results == probes_checked, "different reset probes")
        probes_checked = results
    result = dict(normal=stats, views=views, probes=probes_checked)
    if args.compare:
        require(result == decode((HERE/"results.json").read_bytes()), "changed reset observations")
    with args.out.open("x") as output:
        print(json.dumps(result, indent=2, sort_keys=True), file=output)
    print(stats)
    for name, case in probes_checked.items():
        print(name, case["status"], case.get("event"), case.get("code"))


if __name__ == "__main__":
    main()
