"""A mapped, single-clock OpenSTA experiment using the standalone Rust compiler."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROJECT = ROOT / "examples/stage10/xumi.toml"
FORMATS = ("v", "rtlil")
WIDTHS = {"lhs": 4, "rhs": 4, "sum": 5}
REGISTERS = {"left": 4, "right": 4, "total": 5}


def expected():
    """Independent arithmetic support, not inferred from SDC or a tool report."""
    for port, reg in (("lhs", "left"), ("rhs", "right")):
        for bit in range(4):
            yield f"{port}[{bit}]", f"{reg}[{bit}]"
            for result in range(bit, 5):
                yield f"{reg}[{bit}]", f"total[{result}]"
    for bit in range(5):
        yield f"total[{bit}]", f"sum[{bit}]"


PAIRS = tuple(expected())
CHECKS = tuple((a, b, mode) for a, b in PAIRS for mode in ("min", "max"))
