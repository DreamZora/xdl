"""Independent goldens are the unmodified handwritten files and old generator."""
from pathlib import Path
import re
import unittest

from ...irq_scale import generate
from .expand import Block, mesh, taps, groups, cells, reduce_pairs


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


class Expansion(unittest.TestCase):
    def test_reproduction(self):
        for n in (1, 3, 30, 31, 32):
            for name, build, first, last, source in fragments(n):
                self.assertEqual(splice(name, build(), first, last, source), source)

    def test_static_only(self):
        for bad in (0, -1, 1.5, True, "data_in", 33):
            for fn in (groups, lambda k: mesh(k, 1), lambda k: mesh(1, k)):
                with self.assertRaisesRegex(ValueError, "E_STATIC"):
                    fn(bad)
        for coeff in ((), (0,)*9, (-129,), (128,), ("input",)):
            with self.assertRaisesRegex(ValueError, "E_STATIC"):
                taps(coeff)
        self.assertIn("b = 128)", taps((-128,)).text())
        self.assertIn("b = 127)", taps((127,)).text())

    def test_mesh_boundaries(self):
        for h, w in ((1, 1), (3, 1), (1, 5), (2, 7), (10, 10)):
            source = mesh(h, w).text()
            self.assertEqual(source.count("act_in = west"), h)
            self.assertEqual(source.count("psum_in = 0"), w)
            self.assertEqual(source.count(".act_out"), h*(w-1))
            self.assertEqual(source.count(".psum_out"), w*(h-1))
            self.assertEqual(len(set(re.findall(r"inst (pe\d\d)", source))), h*w)
        self.assertIn("act_in = pe15.act_out, psum_in = pe06.psum_out", mesh(2, 7).text())

    def test_unique_identity(self):
        block = Block()
        block.emit("slot[0]", "first")
        with self.assertRaisesRegex(ValueError, r"E_DUPLICATE.*slot\[0\]"):
            block.emit("slot[0]", "second")

    def test_first_wrong_coordinate_and_missing_tail(self):
        name, make, first, last, source = next(fragments())
        block = make()
        i = 37 - first
        block.lines[i] = block.lines[i].replace("pe11.act_out", "pe13.act_out")
        with self.assertRaisesRegex(ValueError, r"E_LAYOUT Array4:37:\d+ pe12 \(expand.py:\d+\)"):
            splice(name, block, first, last, source)
        with self.assertRaisesRegex(ValueError, "IrqTree:195:1 <end>"):
            splice("IrqTree", groups(30), 105, 197, generate.tree(31).encode())

    def test_odd_reduction(self):
        for n in range(1, 33):
            terms = [f"p{i}" for i in range(n)]
            expr = reduce_pairs(terms)
            self.assertEqual(re.findall(r"p\d+", expr), terms)
            self.assertEqual(expr.count("+%"), n-1)
        self.assertEqual(taps((1,)).lines[-1].strip(), "let total = p0")
        self.assertIn("((p0 +% p1) +% (p2 +% p3)) +% ((p4 +% p5) +% p6)", taps((1,)*7).text())
