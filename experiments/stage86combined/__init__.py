"""Optional combined build of 86f, 87f and the guarded 88f verifier."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
GUARD = HERE.parent / "stage88guard/guard.patch"
