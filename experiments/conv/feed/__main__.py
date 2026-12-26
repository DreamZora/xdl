"""Recompute and optionally export the complete N3 transaction tables."""
import argparse
import json
from pathlib import Path

from ..reference import fixtures
from . import beats
from .audit import audit, summary


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--export", type=Path, help="write one address and tile trace per input")
    args = cli.parse_args()
    expected = json.loads(Path(__file__).with_name("results.json").read_text())
    traces = {case.name: audit(case, beats(case)) for case in fixtures()}
    reports = {name: summary(trace) for name, trace in traces.items()}
    if reports != expected:
        raise ValueError(f"changed transfer table, tile or writeback: {reports}")
    if args.export:
        args.export.mkdir(exist_ok=True, parents=True)
        for name, trace in traces.items():
            (args.export / f"{name}.json").write_text(json.dumps(trace, sort_keys=True) + "\n")
    print(json.dumps(reports, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
