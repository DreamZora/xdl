"""Native interpreter capacity on the exact supplied binary."""
import argparse
import json
import os
from pathlib import Path
import platform
from tempfile import TemporaryDirectory

from ..n4b.scale.native import budget, simulate
from ..stage7d.measure import digest
from .cases import LIMITS, expanded, original
from .inventory import command
from .replay import cold, edits, rate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--json", type=Path, required=True)
    parser.add_argument("--quick", action="store_true")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    budget()
    result = dict(compiler=digest(compiler), quick=args.quick, platform=platform.platform(),
                  python=platform.python_version(), cpus=sorted(os.sched_getaffinity(0)),
                  native={}, scale={})
    for name in ("r6c", "r8", "n4b"):
        with TemporaryDirectory() as tmp:
            case = original(Path(tmp)/name, name)
            report = cold(compiler, case)
            fault = (1, "after", "gpio_o" if name == "r8" else "retire")
            report["edits"] = edits(Path(tmp)/"session", compiler, case, None, fault)
            result["native"][name] = report
            print(name, report["shape"]["children"], report["checked"]["samples"], flush=True)
    for name, (n, limit, over, mismatch) in LIMITS.items():
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            low = expanded(base/"low", name, n)
            high = expanded(base/"high", name, n+1)
            report = dict(largest=n, rejected=n+1, success=cold(compiler, low, limit),
                          guard=cold(compiler, high, over))
            report["edits"] = edits(base/"session", compiler, low, high, mismatch)
            if "checked" not in report["success"] or "refused" not in report["guard"]:
                raise ValueError(f"wrong boundary {name}")
            if name == "n4b_poll" and not args.quick:
                cost = simulate(low.work, [compiler, *command(low.msg)], n)
                if cost["input"]["samples"] != 8059:
                    raise ValueError("incomplete 99-slot poll replay")
                report["full"] = rate(cost, 8059)
            result["scale"][name] = report
            print(name, n, "passed,", n+1, "rejected, recovery OK", flush=True)
    if result["compiler"] != digest(compiler):
        raise ValueError("changed compiler during replay")
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")


if __name__ == "__main__":
    main()
