"""Compare every pin-aware choice with the retained original routed candidates."""
from argparse import ArgumentParser
from collections import Counter
from fractions import Fraction
import json
from pathlib import Path

from experiments.evidence_output import save_report
from experiments.stage175.native.verify import require
from experiments.stage195.systems.__main__ import PROFILES


# Seed 1 from Actions 53175711569 / a84bf3c4: prior timing-3 winners, not
# the weaker unprofiled defaults. No result for the over-capacity design.
BASE = {"toll-2": 89680, "alarm-2": 90578, "alarm-10": 90678, "alarm-15": 90278}


def compare(root, key, result):
    design, _, profile = key.split("/")
    require(result["status"] == "replayed" and result["observations"] == 373, key)
    report = json.loads((root / key / "chip/report.json").read_bytes())
    choice = report["optimization"]
    winner, = (row for row in choice["candidates"] if row["key"] == choice["winner"])
    original = [row for row in choice["candidates"] if "-arrival" not in json.loads(row["key"])[0]]
    counts = Counter(json.loads(row["key"])[0] for row in original)
    expected = Counter()
    for name in ("compact", "compact-swap", "cut-2", "cut-2-swap"):
        expected[name] = 4
        if design != "toll-2" or name.startswith("cut-2"):
            expected[name + "-replicated"] = 4
    require(counts == expected, (key, counts, expected))

    def rank(row):
        a, t = Fraction(row["area"]), Fraction(row["timing"])
        return tuple(map(Fraction, row["score"])), max(a, t), a+t, Fraction(row["peak"]), row["key"]

    best = min((row for row in original if not row["rejected"]), key=rank)
    require(rank(winner) <= rank(best), (key, "worse rank"))
    require(best["slack_ps"].keys() == winner["slack_ps"].keys(), (key, "endpoint set"))
    setup = min(int(v) for k, v in best["slack_ps"].items() if json.loads(k)[4] == "setup")
    margins = result["worst_ps"]
    gain = margins["setup"] - setup
    require((margins["hold"], margins["pulse_high"], margins["pulse_low"]) == (50, 49972, 49962), key)
    require(result["pools"]["registers"] == 2 + int(design.split("-")[1]), key)
    if profile == "timing-3":
        require(setup == BASE[design], (design, setup))
        if design in ("toll-2", "alarm-2"):
            require(gain > 0 and "-arrival" in result["mapping"], (key, gain))
    return dict(original_candidates=len(original), all_candidates=len(choice["candidates"]),
                before=json.loads(best["key"])[0], after=result["mapping"],
                old_setup_ps=setup, new_setup_ps=margins["setup"], gain_ps=gain,
                old_tables=best["occupied"]["tables"], new_tables=result["pools"]["tables"],
                limiting=result["limiting"]["setup"])


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("systems195", type=Path)
    root = parser.parse_args().systems195
    results = json.loads((root / "summary.json").read_bytes())
    require(results["family"] == "model" and results["counts"] == {"replayed": 46, "rejected": 13},
            results["counts"])
    rows = {}
    for design in BASE:
        for profile in PROFILES:
            key = f"{design}/1/{profile}"
            rows[key] = compare(root, key, results["cases"][key])
            print(key, rows[key], flush=True)
    save_report(root / "pin-gains.json", json.dumps(rows, indent=2) + "\n")


if __name__ == "__main__":
    main()
