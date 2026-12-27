"""Read archived pairs, verify completeness and report median / P95 and spread."""
import argparse
import json
from pathlib import Path
from statistics import median


def summary(label, series, rounds):
    pairs = [series[k] for k in ("base", "new")]
    fields = set(pairs[0][0])
    for rows in pairs:
        if len(rows) != rounds or any(set(row) != fields or min(row.values()) <= 0 for row in rows):
            raise ValueError(f"{label}: incomplete pair")
    for field in sorted(fields):
        old, new = [[row[field] for row in rows] for rows in pairs]
        unit = 1e6 if field.endswith("ns") else 1024
        center = median(old)
        spread = 3*median(abs(x-center) for x in old)/center
        change = median(b/a for a, b in zip(old, new))-1
        times = [f"{median(seq)/unit:.3f}/{sorted(seq)[(rounds*95+99)//100-1]/unit:.3f}"
                 for seq in (old, new)]
        print(label, field, *times, f"{change:+.1%}", f"{spread:.1%}", sum(b<a for a,b in zip(old,new)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, nargs="?", default=Path(__file__).parent)
    folder = parser.parse_args().folder
    cli, probe, session = (json.loads((folder/f"{k}.json").read_text()) for k in ("cli", "probe", "session"))
    if cli["binaries"] != session["binaries"] or cli["binaries"]["base"] == cli["binaries"]["new"]:
        raise ValueError("inconsistent compiler identities")
    samples = {"16": 7976, "88": 94, "tree": 128}
    print("path field base_p50/p95 new_p50/p95 paired_change baseline_spread faster_pairs (ms or MiB)")
    for mode in (cli, probe):
        if mode["rounds"] < 7 or mode["binaries"]["base"] == mode["binaries"]["new"]:
            raise ValueError("need at least seven distinct-build pairs")
        for key, n in samples.items():
            case = mode["cases"][key]
            if case["input_sha256"] != cli["cases"][key]["input_sha256"]:
                raise ValueError("changed fixture")
            old, new = case["checks"]["base"], case["checks"]["new"]
            if old["samples"] != n or new["samples"] != n:
                raise ValueError("unchecked sample")
            if mode is cli and old != new:
                raise ValueError("CLI output drift")
            if mode is probe and (old["instructions"] != new["instructions"]
                                  or old["signals"] != new["signals"]
                                  or old["track_bits"] != new["track_bits"]
                                  or old["instrumented"] or new["instrumented"]):
                raise ValueError("changed execution coverage")
            summary(f"{mode['mode']}/{key}", case["samples"], mode["rounds"])
    program = json.loads((folder/"program.json").read_text())
    tree = program["cases"]["tree"]
    if tree["checks"]["base"] != tree["checks"]["new"] or tree["input_sha256"] != cli["cases"]["tree"]["input_sha256"]:
        raise ValueError("isolated program comparison changed the circuit")
    summary("program/tree", tree["samples"], program["rounds"])
    guard = cli["cases"]["89"]
    if guard["checks"]["base"] != guard["checks"]["new"] or "E_TARGET" not in guard["checks"]["new"]["diagnostic"]:
        raise ValueError("changed guard")
    summary("cli/89", guard["samples"], cli["rounds"])
    edits = session["edits"]["samples"]
    for path in sorted(edits["base"]):
        summary("v1/"+path, {key: v[path] for key, v in edits.items()}, len(edits["base"][path]))


if __name__ == "__main__":
    main()
