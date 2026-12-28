"""Recompute per-window observations. An excluded window cannot establish a speedup."""
import argparse
import gzip
import json
from pathlib import Path
from statistics import median

from . import PHASES, issues, require, summarize


def observe(window):
    tables = summarize(window)
    rows = {}
    for name, values in tables.items():
        mapping = PHASES[name][-1]
        runs = [r["values"]["B"] for r in window["runs"][name]]
        share = [(r[mapping]["wall"] + r["verify"]["wall"]) /
                 sum(item["wall"] for item in r.values()) for r in runs]
        timings = {k: round(v["p50_p95"]["B"][0]/1e6, 3)
                   for k, v in values.items() if k != "rss"}
        rows[name] = dict(candidate_p50_ms=timings, map_and_verify_percent=round(median(share)*100, 3),
                          paired_ratio=values["total"]["ratio"],
                          noise=values["total"]["noise"], direction=values["total"]["direction"])
    return dict(excluded=issues(window), observations=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, nargs="?")
    directory = parser.parse_args().directory
    windows = []
    for i in (1, 2):
        path = Path(__file__).with_name(f"{i}.json.gz")
        raw = (directory / f"{i}.json").read_bytes() if directory else gzip.decompress(path.read_bytes())
        windows.append(json.loads(raw))
    for key in ("binaries", "cases"):
        require(windows[0][key] == windows[1][key], "inconsistent inputs or outputs")
    print(json.dumps([observe(w) for w in windows], indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
