"""Resume at the next complete pair, stopping on environment alone."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic, sleep

from ..stage78perf import choose, preflight, sample
from . import LIMIT, read, issues, reference, require


def quiet():
    ceiling = len(os.sched_getaffinity(0)) / 4
    start = monotonic()
    while monotonic()-start < 300:
        row = sample()
        if not row["processes"] and not row["unreadable"] and row["load1"] < .75*ceiling:
            env = preflight()
            choice = choose(env)
            print("precheck", choice, flush=True)
            if not choice["reasons"] and choice["worst_busy"] < .05:
                return
        else:
            print("waiting", row, flush=True)
            sleep(5)
    raise SystemExit("No quiet launch interval, resume later")


def run(args):
    for i in range(1, LIMIT+1):
        folder = args.out / f"run{i}"
        if not folder.exists():
            quiet()
            subprocess.run([sys.executable, "-m", "experiments.stage79a",
                            "--preview", args.preview, "--candidate", args.candidate,
                            "--out", folder], check=True)
        pair = [read(folder/f"{j}.json") for j in (1, 2)]
        require(all(w[key] == v for w in pair for key, v in reference().items()), "wrong workload")
        reasons = [issues(w) for w in pair]
        print(i, reasons, flush=True)
        if not any(reasons):
            return
    raise SystemExit("No eligible pair in four attempts")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for arg in ("preview", "candidate", "out"):
        cli.add_argument("--" + arg, type=Path, required=True)
    run(cli.parse_args())
