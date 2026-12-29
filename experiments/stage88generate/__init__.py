"""Stage 88d isolated typed trace serialization, on top of the 88b verifier."""
from pathlib import Path

from ..stage88release import STATIC
from ..stage88stream import SOURCES as PREVIOUS

HERE = Path(__file__).resolve().parent
PROGRAMS = dict(A=STATIC, B="d7bd73f81c71eefbcf33fdfe3242dffdb8f77dc56beac8ef66619a30f2e8d4f6")
SOURCES = dict(A=PREVIOUS["A"], B="7f3b8e873456bd959f829b63835d31f95fc72eabf8823a96818cc1b0362f9085")
PATCH = HERE / "generate.patch"
