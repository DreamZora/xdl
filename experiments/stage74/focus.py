"""Repeat every adverse time change beyond the preview's within-round spread."""
import argparse
import json
import os
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from . import FILES, digest, fixtures, order, sample
from .report import names, percentiles, require

ARCHIVE = Path(__file__).with_name("rc")
KEYS = ("cli", "session", "kernel", "dual_checked", "four_checked")


def select(table):
    result = {}
    for n in names():
        for key in KEYS:
            r = table[n][key+"_ns"]
            if r["delta_pct"] > r["noise_pct"]:
                result.setdefault(n, []).append(key)
    return result


def elapsed(row, key):
    if key == "four_checked":
        return sum(row[k+"_ns"] for k in ("sv", "v", "rtlil", "gates", "netmap", "four"))
    if key == "dual_checked":
        return sum(row[k+"_ns"] for k in ("sv", "v", "map", "dual"))
    return row[key+"_ns"]


def summarize(table, runs):
    result = {}
    selected = select(table)
    require(set(selected) == set(runs), "missing follow-up")
    for name, keys in selected.items():
        result[name] = {}
        schedule = [(r, label) for r in range(1, 8) for label in order(names().index(name), r)]
        require([(s["round"], s["label"]) for s in runs[name]] == schedule, "wrong repeat order")
        for key in keys:
            groups = {label: [elapsed(s["values"], key) for s in runs[name] if s["label"] == label]
                      for label in ("base", "test", "repeat")}
            require(all(min(group) > 0 for group in groups.values()), "invalid follow-up")
            stats = result[name][key] = {k: percentiles(g) for k, g in groups.items()}
            delta = lambda k: [(b/a-1)*100 for a, b in zip(groups["base"], groups[k], strict=True)]
            stats["delta_pct"] = round(median(delta("test")), 3)
            stats["noise_pct"] = round(median(map(abs, delta("repeat"))), 3)
    return result


def execute(work, raw, table, tools):
    runs = {}
    selected = select(table)
    for name, case, args, meta, want, one in fixtures(work, tools["base"][0]):
        if name not in selected:
            continue
        require(raw["cases"][name]["input"] == meta, f"changed {name} inputs")
        keys = selected[name]
        targets = FILES if "four_checked" in keys else FILES[:3] if "dual_checked" in keys else ()
        output = {}
        data = runs[name] = []
        for r in range(1, 8):
            for label in order(names().index(name), r):
                pair = tools["base" if label == "repeat" else label]
                row, files = sample(work, *pair, case, args, meta, want, one, targets=targets)
                require(files == output.setdefault("files", files), "changed artifact")
                data.append(dict(round=r, label=label, values=row))
            print(name, r, flush=True)
    return runs


def main():
    import gzip
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("compiler", "probe", "candidate", "candidate-probe", "out"):
        parser.add_argument("--"+key, required=True, type=Path)
    parser.add_argument("--cpu", required=True, type=int)
    args = parser.parse_args()
    os.sched_setaffinity(0, {args.cpu})
    raw = json.loads(gzip.decompress((ARCHIVE/"runs.json.gz").read_bytes()))
    table = json.loads((ARCHIVE/"summary.json").read_bytes())["cases"]
    tools = dict(base=[args.compiler.resolve(), args.probe.resolve()],
                 test=[args.candidate.resolve(), args.candidate_probe.resolve()])

    def verify():
        for k, (exe, probe) in tools.items():
            require(digest(exe) == raw["tools"][k]["compiler"] and digest(probe) == raw["tools"][k]["probe"],
                    f"changed {k} executable")

    verify()
    record = dict(cpu=args.cpu, start_load=os.getloadavg(), tools=raw["tools"])
    with TemporaryDirectory() as tmp:
        record["runs"] = execute(Path(tmp), raw, table, tools)
    verify()
    record["end_load"] = os.getloadavg()
    record["summary"] = summarize(table, record["runs"])
    with args.out.open("xb") as f:
        f.write(gzip.compress(json.dumps(record, sort_keys=True).encode(), mtime=0))


if __name__ == "__main__":
    main()
