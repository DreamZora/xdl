"""Check a manifest-selected A→B→A against five independent path expectations."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from ..example_history import ROOT as ORIGINAL
from .adapter import build
from ..project_manifest.__main__ import digest, snapshot

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ORIGINAL / "examples/targets/xdl.toml"
REFERENCE = ROOT / "experiments/sta_probe/demo.v"
ALL = ("design", "sim", "bind", "sta")
# Each edit starts from A, sharing a content-addressed cache across all steps.
EDITS = [
    ("A", None, "", "", 2, ALL),
    ("B", "xdl.toml", "slow.toml", "fast.toml", 1, ("sta",)),
    ("A-again", None, "", "", 2, ()),
    ("speed", "slow.toml", 'speed = "A"', 'speed = "B"', 1, ("sta",)),
    ("indirect", "views.toml", 'A = "slow.lib"', 'A = "fast.lib"', 1, ("sta",)),
    ("liberty", "slow.lib", 'values ("2")', 'values ("1.75")', 1.75, ("sta",)),
    ("package-version", "buffer.toml", "1.0.0", "1.0.1", 2, ("bind", "sta")),
    ("tool-option", "opensta.toml", "timeout_s = 10", "timeout_s = 15", 2, ("sta",)),
    ("source", "demo.xdl", "module demo", "\nmodule demo", 2, ALL),
    ("model", "Buffer.xdl", "module Buffer", "\nmodule Buffer", 2, ALL),
    ("test", "both.jsonl", "}\n", "} \n", 2, ("sim",)),
    ("restored", None, "", "", 2, ()),
]


def expect(actual, wanted, where):
    if actual != wanted:
        raise ValueError(f"{where}: expected {wanted}, got {actual}")


def check(report, delay, shifted=False):
    """Fixed independent path membership and hand-derived min/max budgets."""
    expect(report["binding"]["netlist"], REFERENCE.read_text().replace("BUF2NS", "BUF"), "netlist")
    expect(report["traces"]["both"]["samples"], 2, "both inputs")
    for index, (name, first, last) in enumerate([("demo.a", "x", "fast"),
                                                ("demo.b", "fast", "slow")], 2):
        obj = report["binding"]["objects"][name]
        expect((obj["file"], obj["line"], obj["column"], obj["pins"]),
               ("demo.xdl", index + shifted, 10, {"A": first, "Y": last}), name)
    for case, ports, warnings in [("pass", 2, 0), ("fail", 2, 0), ("missing", 1, 2),
                                  ("typo", 1, 3), ("cut", 2, 0)]:
        row = report["cases"][case]
        budget = 5 if case == "pass" else 3
        missing = [] if case in ("pass", "fail") else ["slow.min", "slow.max"]
        slacks = {"fast.min": delay, "fast.max": budget - delay,
                  "slow.min": None if missing else 2 * delay,
                  "slow.max": None if missing else budget - 2 * delay}
        worst = budget - (1 if missing else 2) * delay
        status = "incomplete" if missing else "violated" if worst < 0 else "met"
        wanted = dict(matched=ports, warnings=warnings, worst_max_ns=worst, slack_ns=slacks,
                      status=status, missing=missing)
        for key, value in wanted.items():
            expect(row[key], value, f"{case}.{key}")


def run(compiler, sta):
    cache, steps, times, profiles = {}, [], [], {}
    with TemporaryDirectory() as tmp:
        work, _ = snapshot(MANIFEST, Path(tmp))
        manifest = work / MANIFEST.name
        # The initially unselected descriptor must be provided separately.
        shutil.copyfile(MANIFEST.parent / "fast.toml", work / "fast.toml")
        for name, file, old, new, delay, expected in EDITS:
            if file:
                path = work / file
                text = path.read_text()
                if old not in text:
                    raise ValueError(f"{path}: edit target missing {old!r}")
                path.write_text(text.replace(old, new))
            warm, hot_ns = build(manifest, compiler, sta, cache)
            cold, cold_ns = build(manifest, compiler, sta, {})
            expect(tuple(hot_ns), expected, f"{name} invalidation")
            expect(tuple(cold_ns), ALL, f"{name} cold run")
            expect(digest(warm), digest(cold), f"{name} warm/cold evidence")
            check(warm, delay, name == "source")
            if not steps:
                initial = warm
            if file:
                path.write_text(text)
            else:
                expect(digest(warm), digest(initial), f"{name} restoration")
            profiles[str(delay)] = warm["cases"]
            steps.append(dict(edit=name, delay_ns=delay, rebuilt=list(hot_ns), sha256=digest(warm),
                              slow_max_ns=warm["cases"]["fail"]["slack_ns"]["slow.max"]))
            times.append(dict(edit=name, warm=hot_ns, cold=cold_ns))
        for file, old, new, error in [
            ("opensta.toml", "2.0.17", "2.0.18", "unsupported tool"),
            ("slow.toml", 'speed = "A"', 'speed = "Z"', "unsupported cell, unit or speed"),
            ("views.toml", "1.0.0", "1.0.1", "expected views@1.0.0"),
            ("buffer.toml", 'data = "A"', 'data = "Y"', "unsupported fixture binding"),
            ("demo.xdl", "data = a.y", "data = x", "netlist"),
        ]:
            path = work / file
            text = path.read_text()
            path.write_text(text.replace(old, new))
            try:
                bad, _ = build(manifest, compiler, sta, cache)
                check(bad, 2)
            except ValueError as exc:
                if error not in str(exc):
                    raise
            else:
                raise ValueError(f"{file}: did not reject {error}")
            path.write_text(text)
            repaired, elapsed = build(manifest, compiler, sta, cache)
            expect((digest(repaired), elapsed), (digest(initial), {}), f"{file} recovery")
    return dict(schema=1, initial=initial, steps=steps, profiles=profiles,
                recovery_checks=5, elapsed_ns=times)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    cli.add_argument("--sta", type=Path, default=shutil.which("sta"))
    group = cli.add_mutually_exclusive_group()
    group.add_argument("--json", type=Path)
    group.add_argument("--check", type=Path)
    args = cli.parse_args()
    if not args.sta:
        cli.error("OpenSTA 2.0.17 required on PATH or via --sta")
    try:
        report = run(args.compiler.resolve(strict=True), args.sta.resolve(strict=True))
        if args.json:
            args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
        if args.check:
            previous = json.loads(args.check.read_text())
            for record in (previous, report):
                record.pop("elapsed_ns", None)
            expect(digest(report), digest(previous), "archived results excluding elapsed time")
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print(exc, file=sys.stderr)
        return 1
    print("9a: 12 warm/cold pairs, 5 scenes each, A→B→A slow.max -1/+1/-1 ns, 5 fault recoveries")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
