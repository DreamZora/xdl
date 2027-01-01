"""Replay the second pair of public regressions on current Actions kits."""
from argparse import ArgumentParser
from collections import Counter
import os
from pathlib import Path
import platform
import sys
import traceback

from .migrate import passage
from .profiles import tally
from .run import Kit, SEEDS, emit

FREEZE = "a11470cfad45f0865d86461130346f4b20b014429b4d3a60191d437d80aaae5e"
SEALED = "0dcd923d36d62158a45be1c6feffb149c21cabc5adc26b2e0abab918be2fd082"


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("xumi", type=Path)
    cli.add_argument("--jit", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    args.out.mkdir(parents=True)
    record = dict(scope="public_regression", revision=os.environ["GITHUB_SHA"],
                  independent_trial=dict(frozen=FREEZE, sealed=SEALED,
                                         runs=["53191409910", "53193363625"]),
                  run=os.environ["GITHUB_RUN_ID"], attempt=os.environ["GITHUB_RUN_ATTEMPT"],
                  host=platform.platform(), python=sys.version, seeds=SEEDS, builds={})
    images = {}
    passed = True
    for label, path, engine in (("default", args.xumi, "interpreter"), ("static-orc", args.jit, "orc")):
        kit = Kit(path, args.out / label, engine)
        record["builds"][label] = {}
        for code, task in (("F96", passage), ("F97", tally)):
            name = task.__name__
            try:
                task(kit)
            except Exception:
                kit.cases[name+"/harness"] = dict(status="failed", reason=traceback.format_exc())
            rows = {k: v for k, v in kit.cases.items() if k.startswith(name+"/")}
            count = Counter(v["status"] for v in rows.values())
            failed = [k for k, v in rows.items() if v["status"] == "failed"]
            ok = bool(rows) and len(rows) == count["passed"]
            passed &= ok
            record["builds"][label][code] = dict(status="passed" if ok else "failed", counts=count,
                                                 first_failure=failed[:1], cases=rows)
            print(label, code, dict(count), failed[:1], flush=True)
            if failed:
                print(rows[failed[0]]["reason"], flush=True)
        images[label] = kit.images
    a, b = images.values()
    different = sorted(k for k in a.keys() | b.keys() if a.get(k) != b.get(k))
    record["images"] = dict(decoded={k: len(v) for k, v in images.items()}, different=different)
    record["status"] = "passed" if passed and not different else "failed"
    emit(args.out/"summary.json", record)
    if record["status"] != "passed":
        raise SystemExit("Physical regression incomplete; see summary.json and per-invocation evidence")


if __name__ == "__main__":
    main()
