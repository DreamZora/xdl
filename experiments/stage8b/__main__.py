"""Replay independent vectors through the Rust storage port tests."""
import argparse
from pathlib import Path
import os
import subprocess
import sys
from tempfile import TemporaryDirectory


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--full", action="store_true",
                     help="also run Python SV/V with Icarus and rebuild the MCU firmware")
    args = cli.parse_args()
    root = Path(__file__).resolve().parents[2]
    python = [sys.executable, "-m"]

    def run(*command, **kwargs):
        subprocess.run(command, cwd=root, check=True, **kwargs)

    run(*python, "unittest", "discover", "-s", "experiments/stage8b", "-t", ".")
    with TemporaryDirectory(prefix="xumi-storage-") as tmp:
        path = Path(tmp)
        banks = path / "banks"
        mcu = path / "mcu.json"
        run(*python, "experiments.stage8b.storage", "--export", banks,
            *(["--rtl"] if args.full else []))
        run(*python, "experiments.stage8b.mcu", "--export", mcu, stdout=subprocess.DEVNULL)
        if args.full:
            fresh = path / "rebuilt.json"
            run(*python, "experiments.stage8b.mcu", "--export", fresh, "--build",
                stdout=subprocess.DEVNULL)
            if fresh.read_bytes() != mcu.read_bytes():
                raise ValueError("rebuilt firmware changes the exported memory cases")
        run("cargo", "test", "--locked", "--test", "storage_port", "--test", "storage_vectors",
            "--test", "storage_mcu", "--", "--include-ignored", "--nocapture",
            env=dict(os.environ, XUMI_STORAGE_DIR=str(banks), XUMI_STORAGE_MCU=str(mcu)))


if __name__ == "__main__":
    main()
