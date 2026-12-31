"""Replay the two fixed local traces on the real multi-cycle IrqCore32."""
import argparse
import json
from pathlib import Path
import platform
from tempfile import TemporaryDirectory

from ...interrupts import local
from ...mcu import replay
from ...stage7d.measure import digest, version
from . import audit, old_rows


def check(work, engines, scenario):
    rows = old_rows(irq=scenario == "load_irq")
    design = replay.leaf(work, local, directory="rv32")
    report, _ = replay.run(work, engines, design, rows, quick=True,
                           audit=lambda observed: audit(observed, scenario=scenario))
    if report["observations"] != audit(rows, scenario=scenario):
        raise ValueError(f"{scenario}: different observations from the hand schedule")
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--orc", type=Path, help="also require explicit ORC in this LLVM build")
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    engines = {"interpreter": args.compiler.resolve(strict=True)}
    if args.orc:
        engines["orc"] = args.orc.resolve(strict=True)
    tools = {k: dict(sha256=digest(v), version=version(v, "--version")) for k, v in engines.items()}
    projects = {}
    for scenario in ("dependencies", "load_irq"):
        with TemporaryDirectory(prefix="xumi-r6b-") as path:
            report = check(Path(path), engines, scenario)
        events = report["observations"]
        print(scenario, report["samples"], "cycles", len(events["commits"]), "commits",
              *report["engines"], "PASS")
        projects[scenario] = report
    if any(digest(v) != tools[k]["sha256"] for k, v in engines.items()):
        raise ValueError("compiler changed during replay")
    result = dict(top="IrqCore32", tools=tools, python=platform.python_version(), projects=projects)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(result, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
