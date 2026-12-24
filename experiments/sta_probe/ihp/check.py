"""Verify pinned IHP SG13G2 Liberty inputs and six OpenSTA 2.0.17 slacks."""

from hashlib import sha256
import os
from pathlib import Path
import re
import subprocess
import sys


# Corner, Liberty SHA-256, min and max slack (ns).
CASES = (
    ("fast_1p32V_m40C", "f191a3132d0f2f59ca2721884cdb1d8360c8fbf3e0012056af62583dd69ae701",
     "0.18354", "0.10254"),
    ("typ_1p20V_25C", "7677a8918689f452e80405ad16a83e744709342574f2aedcc507c2758986b396",
     "0.26799", "0.00601"),
    ("slow_1p08V_125C", "1ac6a0301184b3a8aa1a4a01910967f624c8e869517777f529985f11f04588c3",
     "0.41389", "-0.14624"),
)


def check(directory):
    for corner, digest, early, late in CASES:
        library = directory / f"sg13g2_stdcell_{corner}.lib"
        if sha256(library.read_bytes()).hexdigest() != digest:
            raise SystemExit(f"SHA-256 mismatch: {library}")
        run = subprocess.run(
            ["sta", "-no_init", "-no_splash", "-exit", "timing.tcl"],
            cwd=Path(__file__).resolve().parent,
            env={**os.environ, "IHP_LIB": str(library)},
            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=20,
        )
        log = run.stdout
        paths = re.findall(r"Startpoint: (\S+).*\nEndpoint: (\S+).*\n"
                           r"Path Group: (\S+)\nPath Type: (\S+)", log)
        slacks = re.findall(r"(-?\d+\.\d+)\s+slack \((\w+)\)", log)
        expected = [(value, "VIOLATED" if float(value) < 0 else "MET")
                    for value in (early, late)]
        if (run.returncode or "Warning:" in log or "Error:" in log
                or paths != [("x", "y", "io", mode) for mode in ("min", "max")]
                or slacks != expected):
            raise SystemExit(f"{corner}: expected min/max {expected}\n{log}")
        print(f"{corner}  min {early} ns  max {late} ns  {slacks[1][1]}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: python3 check.py LIBERTY_DIRECTORY")
    check(Path(sys.argv[1]).resolve())
