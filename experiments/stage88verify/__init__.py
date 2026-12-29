"""Stage 88e: compare strict trace-row verification to the isolated 88d build."""
from pathlib import Path

from ..stage88generate import PROGRAMS as PREVIOUS, SOURCES as BEFORE

HERE = Path(__file__).resolve().parent
PROGRAMS = dict(A=PREVIOUS["B"], B="d5e210ebb11b11d46062e9976935bf4ef6b2e0b4b43b1a99862d0d7b28a8f87e")
SOURCES = dict(A=BEFORE["B"], B="6524b9b40094c422c9bb1868fc589ba3adc77529e952b707e3ad0e0bc55883e0")
PATCH = HERE / "verify.patch"
