"""Launch the four original system harnesses on newly generated compiler outputs."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys

from ..build import binary, identity
from ...stage74.report import require

TASKS = {
    "n4b": ["n4b.hardware", "--profile", "irq", "--jobs", "4"],
    "r8": ["r8.hardware", "--jobs", "8"],
    "r6c": ["r6c.hardware", "--core", "pipe", "--profile", "race", "--jobs", "4"],
    "faults": ["r8.hardware.faults"],
}


def replay(build, folder):
    receipt = identity(build)
    exe = binary(build, "B")
    folder.mkdir()
    scratch = folder / "tmp"
    scratch.mkdir()

    def launch(name):
        module, *options = TASKS[name]
        cmd = [sys.executable, "-m", "experiments." + module, "--compiler", exe,
               *options, "--json", folder / f"{name}.json"]
        log = folder / (name + ".log")
        with log.open("xb") as stream:
            rc = subprocess.run(cmd, env=dict(os.environ, TMPDIR=str(scratch)),
                                stdout=stream, stderr=subprocess.STDOUT).returncode
        require(rc == 0, f"{name} failed, see {log}")
        print(name, "passed", flush=True)

    with ThreadPoolExecutor(max_workers=len(TASKS)) as pool:
        list(pool.map(launch, TASKS))
    require(identity(build) == receipt, "compiler changed during hardware replay")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("work", type=Path)
    opts = parser.parse_args()
    replay(opts.build.resolve(strict=True), opts.work.resolve())
