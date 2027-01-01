"""Replay the two public physical regressions with the paired Actions kits."""
from argparse import ArgumentParser
from collections import Counter
import os
from pathlib import Path
import platform
import sys
import traceback

from .harness import Kit, emit
from .migration import delta
from .profiles import relay

FREEZE = "43051ffcd529a2b0762adc55377ea27983132b993e6634707b5b2936b585560f"
SEALED = "6e7099379bcc59ed38ec18f25044c715d3c164979f37fbdbfe9f304386e2a308"


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("xumi", type=Path)
    cli.add_argument("--jit", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    args.out.mkdir(parents=True)
    summary = dict(scope="public_regression", revision=os.environ["GITHUB_SHA"],
                   independent_trial=dict(frozen=FREEZE, sealed=SEALED,
                                          runs=["53183405584", "53185119443"]),
                   run=os.environ.get("GITHUB_RUN_ID"), host=platform.platform(),
                   python=sys.version, seeds=[1, 7, 41], builds={})
    images = {}
    success = True
    for build, exe, engine in (("default", args.xumi, "interpreter"), ("static-orc", args.jit, "orc")):
        kit = Kit(exe, args.out / build, engine)
        results = {}
        for task in (delta, relay):
            name = task.__name__
            print(f"{build} {name}", flush=True)
            try:
                task(kit)
            except Exception:
                kit.cases[name+"/harness"] = dict(status="failed", reason=traceback.format_exc())
            cases = {k: v for k, v in kit.cases.items() if k.startswith(name + "/")}
            counts = Counter(v["status"] for v in cases.values())
            failures = [k for k, v in cases.items() if v["status"] == "failed"]
            passed = counts["passed"] > 0 and counts["passed"] == len(cases)
            results[name] = dict(status="passed" if passed else "failed", counts=counts,
                                 first_failure=failures[:1], cases=cases)
            success &= passed
            print(f"{build}/{name}: {counts}, first failure {failures[:1]}", flush=True)
        images[build] = kit.images
        summary["builds"][build] = results
    one, two = images.values()
    different = sorted(k for k in one.keys() | two.keys() if one.get(k) != two.get(k))
    summary["images"] = dict(decoded={k: len(v) for k, v in images.items()}, different=different)
    summary["status"] = "passed" if success and not different else "failed"
    emit(args.out / "summary.json", summary)
    if summary["status"] != "passed":
        raise SystemExit("Public physical regression incomplete; see summary.json and case diagnostics")


if __name__ == "__main__":
    main()
