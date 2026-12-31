"""Run the public first-round experiments without touching the archived results."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]


def run(name, orc, quick):
    command = [sys.executable, "-m", f"experiments.round1.{name.split('-')[0]}"]
    if name != "interfaces":
        command.extend(["--compiler", "target/release/xumi"])
        if orc and name != "fields.system":
            command.extend(["--orc", str(orc)])
        if quick and name not in ("fields.system", "monitor"):
            command.append("--quick")
    if name == "control-ordered":
        command.append("--ordered")
    print("running", name, flush=True)
    subprocess.run(command, cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
    return name


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--quick", action="store_true", help="unit tests and selected Xumi replays")
    cli.add_argument("--orc", type=Path, help="LLVM ORC compiler, required for the full run")
    cli.add_argument("--jobs", type=int, default=1)
    args = cli.parse_args()
    if args.jobs < 1 or (not args.quick and not args.orc):
        cli.error("positive --jobs and a separate --orc build for the full run are required")
    orc = args.orc.resolve(strict=True) if args.orc else None
    files = [ROOT / "target/release/xumi"] + ([orc] if orc else [])

    def identity():
        return [sha256(f.read_bytes()).hexdigest() for f in files]

    before = identity()
    subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "experiments/round1",
                    "-t", "."], cwd=ROOT, check=True)
    tasks = ["interfaces", "control", "control-ordered", "fields", "generate", "indices", "monitor"]
    if not args.quick:
        tasks.extend(["signed", "fields.system"])
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        results = [pool.submit(run, task, orc, args.quick) for task in tasks]
        passed = [item.result() for item in results]
    if identity() != before:
        raise ValueError("compiler changed during the run")
    print(json.dumps(dict(quick=args.quick, passed=passed, binaries=before)))


if __name__ == "__main__":
    main()
