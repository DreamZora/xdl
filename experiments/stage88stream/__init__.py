"""Isolated per-entry trace comparison on the RC2 source."""
from hashlib import sha256
from pathlib import Path

from ..stage88map import BASE

HERE = Path(__file__).resolve().parent
PROGRAMS = {"A": BASE, "B": "88f40d39d155adfb071918faa485e0de0e8089e195d64537a9656ed5f59d9e67"}
SOURCES = {"A": "a4a0831fb84adf6dab93ef807b63bd7089e647180112fae37b626ff13fe8d7a8",
           "B": "f7f3758e7d8b91f28d2b88e64e3a9b1613fbef902a4ff40c92a7117e9b42ae35"}


def patch_hash():
    # The measured patch used a single space for each empty context line.
    raw = (HERE / "stream.patch").read_bytes()
    return sha256(raw.replace(b"\n\n", b"\n \n")).hexdigest()
