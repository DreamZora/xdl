"""Pair tree/base and tree/size OpenSTA checks by logical endpoint and mode."""
import argparse
import csv
from decimal import Decimal
from itertools import product
from pathlib import Path

from xumi_tools.project import digest, encoded
from xumi_tools.timing import LIBRARIES, require
from ..stage30c import FORMATS, WIDTHS, pairs
from ..stage30c.measure import load
from . import HERE

PROFILES = ("base", "size")
MODES = ("max", "min")
HEADER = ["start", "end", "mode", "arrival_fs", "required_fs", "slack_ns"]


def read_table(path, width, view):
    require(digest(path) == view["table_sha256"], "E_DIGEST", path)
    expected = {(a, b, m) for a, b in pairs(width) for m in MODES}
    table = {}
    with path.open(newline="") as stream:
        rows = csv.reader(stream, delimiter="\t")
        require(next(rows, None) == HEADER, "E_HEADER", path)
        for start, end, mode, arrival, required, slack in rows:
            key = (start, end, mode)
            require(key in expected and key not in table, "E_COVERAGE", f"{path} {key}")
            a, r, s = int(arrival), int(required), Decimal(slack)
            # OpenSTA rounds these three observations separately to femtoseconds.
            computed = r-a if mode == "max" else a-r
            require(abs(computed - s*10**6) <= 1, "E_SLACK", f"{path} {key}")
            table[key] = a, r, s
    require(set(table) == expected and len(table) == view["observed"], "E_COVERAGE",
            f"{path} missing {sorted(expected - table.keys())[:3]}")
    for mode in MODES:
        summary = view[mode]
        slacks = [v[2] for k, v in table.items() if k[2] == mode]
        worst = table[summary["start"], summary["end"], mode]
        require(worst == (summary["arrival_fs"], summary["required_fs"], min(slacks))
                and min(slacks) == Decimal(summary["slack_ns"])
                and sum(s < 0 for s in slacks) == summary["violations"], "E_SUMMARY", f"{path} {mode}")
    return table


def distribution(base, size, mode):
    changes = []
    for (a, b, m), old in base.items():
        if mode != m:
            continue
        new = size[a, b, m]
        if a.startswith("entry["):
            changes.append((new[2]-old[2], a, b, old[2], new[2]))
        else:
            require(old == new, "E_IO", f"{a} -> {b} {m}")
    changes.sort()  # Ties use the logical names, independent of TSV row order.

    def point(delta, start, end, before, after):
        return dict(start=start, end=end, base_ns=str(before), size_ns=str(after), delta_ns=str(delta))

    return dict(improved=sum(d > 0 for d, *_ in changes),
                regressed=sum(d < 0 for d, *_ in changes),
                unchanged=sum(d == 0 for d, *_ in changes),
                largest_loss=point(*changes[0]) if changes[0][0] < 0 else None,
                fixed=sum(before < 0 <= after for *_, before, after in changes),
                introduced=[point(*row) for row in changes if row[3] >= 0 > row[4]])


def summarize(root):
    rows = load(root/"report.json")["rows"]
    results = []
    for width, fmt in product(WIDTHS, FORMATS):
        selected = {}
        for profile in PROFILES:
            case = ("tree", width, fmt, profile)
            matches = [r for r in rows if (r["name"], r["width"], r["fmt"], r["profile"]) == case]
            require(len(matches) == 1 and matches[0]["model"] == LIBRARIES, "E_CASE", case)
            selected[profile] = matches[0]
        for name in ("Probe.xum", "XFirstOne.xum", "design.il", "design.sdc"):
            require(selected["base"]["sha256"][name] == selected["size"]["sha256"][name],
                    "E_INPUT", f"{width} {fmt} {name}")
        for corner in LIBRARIES:
            tables, hashes = [], {}
            for profile, row in selected.items():
                view = row["views"][corner]
                path = root/f"tree-{width}-{fmt}-{profile}"/f"{corner}.tsv"
                tables.append(read_table(path, width, view))
                hashes[profile] = view["table_sha256"]
            result = dict(width=width, fmt=fmt, corner=corner, table_sha256=hashes,
                          io_pairs_unchanged=sum(not a.startswith("entry[") for a, _ in pairs(width)))
            for mode in MODES:
                result[mode] = distribution(*tables, mode)
            results.append(result)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="run directory printed by python3 -m experiments.stage35a")
    parser.add_argument("--compare", action="store_true", help="check against the archived paths.json")
    args = parser.parse_args()
    try:
        results = summarize(args.root)
        if args.compare:
            reference = load(HERE/"paths.json")
            require(len(results) == len(reference), "E_DRIFT", "view count")
            for row, prior in zip(results, reference):
                require(row == prior, "E_DRIFT", (row["width"], row["fmt"], row["corner"]))
        else:
            (args.root/"paths.json").write_bytes(encoded(results))
        for row in results:
            print(row["width"], row["fmt"], row["corner"],
                  "setup/hold regressions", row["max"]["regressed"], row["min"]["regressed"],
                  "new violations", sum(len(row[m]["introduced"]) for m in MODES))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
