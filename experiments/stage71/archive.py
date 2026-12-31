"""71b's published inputs and harness, independent of the program being evaluated."""
import json
from pathlib import Path
import subprocess
import sys

from ..evidence import read_json, snapshot
from . import require, save

# The recorded runner (1890593e) plus its first published report. The input
# trees and the runner are identical at both revisions.
REVISION = "5d1e34eb1367dcfc8070c610e3a9ccc8b77acad8d8552bd03c93383b9e7f333e"


def reference(stage):
    return read_json(REVISION, Path("experiments") / stage / "results.json")


def compare(compiler, orc, out, jobs, receipt):
    """Rebuild all suites with the caller's binaries but 71b's exact inputs."""
    require(not out.exists(), f"expected a new output directory: {out}")
    args = [sys.executable, "-B", "-m", "experiments.stage71", "--compare",
            "--compiler", compiler, "--orc", orc, "--out", out, "--jobs", str(jobs)]
    if receipt:
        args.extend(["--receipt", receipt.resolve(strict=True)])
    print(f"71b: replaying the historical harness and inputs at {REVISION}", flush=True)
    with snapshot(REVISION) as tree:
        subprocess.run(args, cwd=tree, check=True)
    record_inputs(out)


def record_inputs(out):
    """Keep the public results.json contract used by release checks 77 and 83."""
    lock = json.loads((out / "errors/60ram/lock.json").read_bytes())
    package = lock["packages"]["ice40.ram"]
    expected = reference("stage54ram")["extensions"]["packages"]["ice40.ram"]
    require(package["version"] == expected["version"] and package["files"] == expected["files"],
            "71b: wrong ice40.ram version or files")
    save(out / "inputs.json", {"revision": REVISION, "ice40.ram": package["version"]})
