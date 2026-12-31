"""Run the same checked cold/warm edit and CLI protocol as the DSP baselines."""
import argparse
import json
from pathlib import Path
from types import SimpleNamespace

from ..baselines.measure import measure
from ..stage7d.interactive import percentiles
from ..stage8b.simulation.trace import project
from .__main__ import FAULTS, SOURCE
from .hardware import state
from .oracle import Case, model, stimuli


def suite():
    case = Case()
    widths = case.ports[1]
    return [(r["inputs"], project(r["after"], widths), project(r["before"], widths))
            for r in model(case, stimuli(case))], None


def collect(binary):
    before, after, (i, phase, signal, expected, actual) = FAULTS["move"]
    fault = (SOURCE.name, before, after, (i, phase, signal, int(expected, 2), int(actual, 2)))
    spec = SimpleNamespace(SEED=937, GRAPH={"Window": {}}, SOURCES=[SOURCE],
                           FAULTS={"move": fault}, suite=suite)
    result = measure(binary, spec, rounds=101, cold_rounds=11)
    counts = result["counts"]
    counts["memory_bits"] = state(Case())["storage"]
    if counts["register_bits"] + counts["memory_bits"] != sum(state(Case()).values()):
        raise ValueError("IR register count and expected state differ")
    return result


def summary(result):
    for key, pair in result["times_ns"].items():
        print(key, "cold/warm p50,p95 ns", *(percentiles(pair[k]) for k in ("cold", "warm")))
    for key, values in result["cold"].items():
        print(key, "p50,p95 ns", percentiles(values["ns"]), "max RSS KiB", max(values["peak_kib"]))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--json", type=Path)
    mode.add_argument("--summary", type=Path)
    args = cli.parse_args()
    result = json.loads(args.summary.read_text()) if args.summary else collect(args.compiler.resolve(strict=True))
    summary(result)
    if args.json:
        args.json.write_text(json.dumps(result, separators=(",", ":")) + "\n")
