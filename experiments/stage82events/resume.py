"""Wait for room on an idle core before launching each additional full pair."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from time import monotonic, sleep

from ..stage78perf import choose, preflight, sample
from .screen import inspect


def quiet():
    start = monotonic()
    while True:
        row = sample()
        if row["processes"] or row["unreadable"] or row["load1"] >= 5.5:
            print("wait", row, flush=True)
            sleep(5)
        else:
            env = preflight()
            choice = choose(env)
            peak = max(s["load1"] for w in env["windows"] for s in w["samples"])
            print("screen", choice, peak, flush=True)
            if not choice["reasons"] and peak < 5.5:
                return env
        if monotonic()-start > 180:
            raise SystemExit("No idle interval in three minutes. No new trials started.")


def run(args):
    for i in range(1, 5):
        folder = args.out/("run" if i == 1 else f"group{i}")
        if not folder.exists():
            if i == 1:
                raise ValueError("need the initial run pair")
            ready = quiet()
            subprocess.run([sys.executable, "-m", "experiments.stage82events",
                            "--baseline", args.baseline, "--candidate", args.candidate,
                            "--out", folder], check=True)
            (folder/"ready.json").write_text(json.dumps(ready, sort_keys=True)+"\n")
        eligibility = inspect(folder)
        print(i, eligibility, flush=True)
        if eligibility["eligible"]:
            return


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("baseline", "candidate", "out"):
        cli.add_argument("--"+name, type=Path, required=True)
    run(cli.parse_args())
