"""Recreate the independent input/output streams and inspect the archived measurements."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from ..n4b.scale import vectors
from ..stage16.summary import summary


def trace(n, limit, record):
    inputs, outputs = sha256(), sha256()
    size = 0

    def add(row):
        nonlocal size
        raw = (json.dumps(row, sort_keys=True, separators=(",", ":"))+"\n").encode()
        size += len(raw)
        outputs.update(raw)

    for i, row in enumerate(vectors(n, limit), 1):
        inputs.update((json.dumps(row, separators=(",", ":"))+"\n").encode())
        add(dict(sample=i, before=row.get("before"), after=row["expect"]))
    add(dict(samples=i, checked=i, engine="interpreter", status="ok"))
    if size != record["bytes"] or outputs.hexdigest() != record["sha256"]:
        raise ValueError(f"{n} systems, {i} samples: stale output")
    if "input" in record and record["input"] != dict(samples=i, sha256=inputs.hexdigest()):
        raise ValueError(f"{n} systems: stale stimulus")


def verify(r):
    if (r["rounds"] < 7 or r["cli"]["input_sha256"] != r["probe"]["input_sha256"]
            or any(r[k]["base"] == r[k]["new"] for k in ("compilers", "probes"))):
        raise ValueError("incompatible benchmark pair")
    for key in ("base", "new"):
        trace(88, 94, r["cli"]["checks"][key])
        p = r["probe"]["checks"][key]
        if (p["instrumented"] or not p["track_bits"] or p["samples"] != 94
                or p["instructions"] != 291543 or p["slots"] != 315634 or p["signals"] != 176023):
            raise ValueError("changed evaluation coverage")
        a, err, b = r["guard_"+key]
        stop = 89 if key == "base" else 100
        if ([q["n"] for q in (a, err, b)] != [stop-1, stop, stop-1]
                or a["sv"] != b["sv"] or err["diagnostic"]["code"] != "E_TARGET"):
            raise ValueError("wrong guard or recovery")
    for n, charged in ((89, 934256), (99, 1039094), (100, 1049580)):
        case = r[str(n)]
        if (case["charged"] != charged or case["raw"] != 11830*n+9*((n+15)//16)+4
                or case["base"]["input"] != case["new"]["input"] or case["names"] > 64 << 20
                or case["base"]["status"] != "guard"):
            raise ValueError(f"{n}: different input or charge")
        if n < 100:
            trace(n, n+6, case["new"])
        elif case["new"]["diagnostic"] != case["base"]["diagnostic"]:
            raise ValueError("guard changed")
    trace(99, None, r["99"]["full"])
    for tag, n in (("new_error", 88), ("former_limit_error", 89), ("largest_error", 99)):
        event = r[tag]["event"]
        expected = list(vectors(n, 2))[1]["expect"]
        if ((event["index"], event["phase"], event["signal"]) != (2, "after", "y0")
                or (event["expected"], event["actual"]) != (expected["y0"], expected["y1"])):
            raise ValueError("bad first difference")
    if (r["old_error"] != r["new_error"] or r["retry"]["code"] != "E_TARGET"
            or r["retry"]["instance"] != "Fabric.p0.p0.boot"):
        raise ValueError("diagnostic drift")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, nargs="?", default=Path(__file__).parent)
    folder = parser.parse_args().directory
    r = json.loads((folder/"results.json").read_text())
    verify(r)
    secondary = json.loads((folder/"secondary.json").read_text())
    for key, tree, turns in (("base", 102292, 24407), ("new", 110365, 24965)):
        data = secondary[key]
        a, b = data["tree"]["cases"]
        x, y, z = data["arbitration"]
        if (data["compiler"] != r["compilers"][key] or not a["charged"] <= 1 << 20 < b["charged"]
                or [a["children"], b["children"]] != [tree, tree+1]
                or [q["children"] for q in (x, y, z)] != [turns, turns+1, turns]
                or y["code"] != "E_TARGET" or x["sv_sha256"] != z["sv_sha256"]
                or data[str(turns)]["samples"] != 61 or data[str(turns+1)]["samples"]):
            raise ValueError("secondary boundary changed")
    print("path field base_p50/p95 new_p50/p95 paired_change baseline_spread faster_pairs (ms or MiB)")
    for mode in ("cli", "probe"):
        summary(mode, r[mode]["samples"], r["rounds"])


if __name__ == "__main__":
    main()
