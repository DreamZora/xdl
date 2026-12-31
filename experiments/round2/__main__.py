"""Reproduce the public round 2 comparisons without changing checked-in results."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from ..stage7d.measure import digest
from .widths.build import ROOT, compiler

GROUPS = {"A": ("layout", "banks"), "B": ("monitor",), "C": ("elastic", "enable"),
          "D": ("widths", "ranges", "names"), "E": ("resources", "known")}
JIT = {"banks", "elastic", "enable", "ranges", "widths"}


def run(task, out, quick, orc):
    command = [sys.executable, "-m", "experiments.round2." + task]
    if quick:
        command.append("--quick")
    if orc and task in JIT:
        command.extend(["--orc", compiler(True) if task == "widths" else orc])
    result = out / (task + ".json")
    print(f"running {task}", flush=True)
    command.extend(["--json", result])
    with (out / (task + ".log")).open("w") as log:
        status = subprocess.run(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
    if status.returncode:
        detail = (out / (task + ".log")).read_text()
        raise RuntimeError(f"{task} exited {status.returncode}\n{detail[-2500:]}")
    if not json.loads(result.read_text()):
        raise ValueError(f"{task} returned an empty report")
    print(f"passed {task}", flush=True)
    return task, digest(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--orc", type=Path, help="normal LLVM-enabled xumi, separate from widths")
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--out", type=Path, help="new or empty output directory")
    args = parser.parse_args()
    if args.jobs < 1 or (not args.quick and not args.orc):
        parser.error("positive --jobs required, full runs also require --orc")
    orc = args.orc.resolve(strict=True) if args.orc else None
    files = {"compiler": ROOT/"target/release/xumi", "candidate": compiler(False)}
    if orc:
        files.update(orc=orc, candidate_orc=compiler(True))
    if not all(p.is_file() for p in files.values()):
        parser.error("build the release and isolated widths candidates first (see round2/README.md)")
    if len({p.resolve() for p in files.values()}) != len(files):
        parser.error("supply separate build artifacts")
    binaries = {k: digest(p) for k, p in files.items()}
    subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "experiments/round2",
                    "-t", "."], cwd=ROOT, check=True)
    with (nullcontext(args.out) if args.out else TemporaryDirectory()) as target:
        out = Path(target).resolve()
        out.mkdir(exist_ok=True, parents=True)
        if any(out.iterdir()):
            parser.error("use a new or empty --out directory")
        reports = {}
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            for group, tasks in GROUPS.items():
                # E includes end-to-end timing. Keep each recording isolated.
                if group == "E":
                    reports.update(run(task, out, args.quick, orc) for task in tasks)
                else:
                    reports.update(pool.map(lambda t: run(t, out, args.quick, orc), tasks))
        if binaries != {k: digest(p) for k, p in files.items()}:
            raise ValueError("a compiler changed during the run")
        summary = dict(binaries=binaries, quick=args.quick, reports=reports)
        (out / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
        print(f"{len(reports)} comparisons passed. Quick={args.quick}")


if __name__ == "__main__":
    main()
