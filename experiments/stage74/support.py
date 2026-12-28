"""Bind full replays, hardware costs and diagnostic tests to both measured binaries."""
import argparse
import gzip
import json
from pathlib import Path

from ..stage7d.measure import digest
from . import order
from .fallback import CHECKS
from .report import percentiles, require, sha

ROOT = Path(__file__).resolve().parents[1]
SOURCES = {"area": "stage67area/results.json", "probe": "stage74probe/results.json",
           "full": "stage74systems/full.json"}


def match(tools, reports, edge):
    for label, info in tools.items():
        require(edge[label] == info["compiler"], "wrong binary in map checks")
        for kind, reference in SOURCES.items():
            expected = json.loads((ROOT / reference).read_bytes())
            if kind == "area":
                expected["tools"]["xdl"]["sha256"] = info["compiler"]
                expected["tools"]["xdl"]["version"] = info["version"]
            else:
                expected["compiler"] = info["compiler"]
                if kind == "probe":
                    expected["probe"] = info["probe"]
            require(reports[label][kind] == expected, f"changed {label} {kind} evidence")
    require(set(edge["cases"]) == set(CHECKS), "missing map check")
    blank = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    for i, (key, error) in enumerate(CHECKS.items()):
        row = edge["cases"][key]
        result = row["outcome"]
        require(sha(row["sha256"]) and row["size"] > 0 and result["code"] == int(bool(error)),
                f"wrong map check {key}")
        for channel in ("stdout", "stderr"):
            empty = (channel == "stdout") == bool(error)
            require(sha(result[channel]) and (result[channel] == blank) == empty, "bad channel")
        pairs = [(r, label) for r in range(1, 8 if i < 3 else 2) for label in order(i, r)]
        require([(r, k) for r, k, _, _ in row["runs"]] == pairs and
                all(min(t, p) > 0 for _, _, t, p in row["runs"]), "incomplete map checks")
        require(row["ns"] == {k: percentiles([t for _, s, t, _ in row["runs"] if s == k])
                              for k in ("base", "test", "repeat")}, "wrong percentiles")


def check(out):
    tools = json.loads(gzip.decompress((out / "runs.json.gz").read_bytes()))["tools"]
    evidence = json.loads(gzip.decompress((out / "support.json.gz").read_bytes()))
    match(tools, evidence["reports"], evidence["maps"])


def pack(work, out):
    reports = {}
    for label in ("base", "test"):
        files = dict(area=work / f"area-{label}/results.json", full=work / f"{label}-full.json",
                     probe=work / f"{label}-probe.json")
        reports[label] = {k: json.loads(path.read_bytes()) for k, path in files.items()}
    edge = json.loads((work / "fallback.json").read_bytes())
    data = dict(reports=reports, maps=edge)
    tools = json.loads(gzip.decompress((out / "runs.json.gz").read_bytes()))["tools"]
    match(tools, reports, edge)
    dest = out / "support.json.gz"
    with dest.open("xb") as f:
        f.write(gzip.compress(json.dumps(data, sort_keys=True).encode(), mtime=0))
    print(digest(dest))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    pack(args.work, args.out)
