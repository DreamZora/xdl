"""Replay the phase-one RTL corpus and interleave timings with a trusted checkout."""

import argparse
from importlib import import_module
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from random import Random
from statistics import median
import sys
from time import perf_counter_ns

from .frontend import compile_source


def load_baseline(root):
    # Give the old relative imports a private package in this same interpreter.
    init = root / "experiments/syntax/__init__.py"
    spec = spec_from_file_location("_xumi_baseline", init)
    package = module_from_spec(spec)
    sys.modules[spec.name] = package
    spec.loader.exec_module(package)
    return (import_module(spec.name + ".frontend").compile_source,
            import_module(spec.name + ".suite"))


def check(root, baseline, suite):
    defaults = []
    count = 0
    for circuit, params, _ in suite.cases():
        for variant in suite.VARIANTS:
            path = root / "examples" / circuit / f"{variant}.xum"
            text = path.read_text()
            if baseline(text, params).rtl() != compile_source(text, params).rtl(comments=False):
                raise SystemExit(f"RTL mismatch: {path} {params}")
            if not params:
                defaults.append((variant, text))
            count += 1
    clocks = sorted((root / "examples/clocks").glob("*.xum"))
    if (count, len(defaults), len(clocks)) != (108, 42, 7):
        raise SystemExit("expected the 2a5d33c40f83 corpus of 108 configurations and 7 clock cases")
    for path in clocks:
        text = path.read_text()
        old, new = baseline(text), compile_source(text)
        dual = path.stem == "both"
        if old.rtl(simulation=dual) != new.rtl(simulation=dual, comments=False):
            raise SystemExit(f"RTL mismatch: {path}")
        if dual:
            for design in (old, new):
                try:
                    design.rtl()
                except ValueError as exc:
                    if "E_TARGET" not in str(exc):
                        raise
                else:
                    raise SystemExit("unexpected acceptance of dual-edge synthesis")
    print(f"{count + len(clocks)} identical RTL outputs, dual-edge rejection preserved")
    return defaults


def measure(tasks, compilers, variants, rounds):
    # check() has already warmed both implementations. Pair by input and
    # randomize which goes first to reduce the impact of CPU speed changes.
    rng = Random(42)
    samples = {(v, i): [] for v in variants for i in (0, 1)}
    for _ in range(rounds):
        rng.shuffle(tasks)
        totals = dict.fromkeys(samples, 0)
        for variant, text in tasks:
            first = rng.randrange(2)
            for i in (first, 1 - first):
                compile_one = compilers[i]
                start = perf_counter_ns()
                if i == 0:
                    compile_one(text).rtl()
                else:
                    compile_one(text).rtl(comments=False)
                totals[variant, i] += perf_counter_ns() - start
        for key, elapsed in totals.items():
            samples[key].append(elapsed)
    print(f"Median per 14 default designs, {rounds} rounds, seed 42 (microseconds)")
    for variant in variants:
        old, new = (median(samples[variant, i]) / 1000 for i in (0, 1))
        print(f"{variant}: baseline {old:.1f}, current {new:.1f}, {new / old - 1:+.1%}")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("baseline", type=Path, help="trusted 2a5d33c40f83 checkout (executes its Python code)")
    cli.add_argument("--rounds", type=int, default=201, help="0 for RTL comparison only")
    args = cli.parse_args()
    if args.rounds < 0:
        cli.error("rounds must be nonnegative")
    old, suite = load_baseline(args.baseline.resolve())
    tasks = check(args.baseline, old, suite)
    if args.rounds:
        measure(tasks, (old, compile_source), suite.VARIANTS, args.rounds)
