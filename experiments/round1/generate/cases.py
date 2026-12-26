"""Independent goldens are the unmodified handwritten files and old generator."""
from pathlib import Path

from ...irq_scale import generate
from .expand import mesh, taps, groups, cells


EXAMPLES = Path(__file__).resolve().parents[3] / "examples"
COEFF = (111, -101, 89, -77, 65)


def fragments(n=31):
    yield "Array4", lambda: mesh(4, 4), 13, 61, (EXAMPLES / "tiny_tpu/Array4.xdl").read_bytes()
    yield "Fir5", lambda: taps(COEFF), 15, 32, (EXAMPLES / "dsp/Fir5.xdl").read_bytes()
    yield "IrqTree", lambda: groups(n), 12+3*n, 11+6*n, generate.tree(n).encode()
    yield "IrqBank", cells, 43, 106, generate.bank().encode()


def splice(name, block, first, last, source):
    lines = source.splitlines(keepends=True)
    block.check(name, first, b"".join(lines[first-1:last]).decode())
    return b"".join(lines[:first-1]) + block.text().encode() + b"".join(lines[last:])
