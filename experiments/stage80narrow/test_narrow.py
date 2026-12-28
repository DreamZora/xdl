"""Offline checks for source binding, four-state precision and application ablations."""
from copy import deepcopy
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..narrow_fix import BEFORE, CURRENT
from ..narrow_fix.levels import patterns
from ..stage6a.oracle import vectors_text
from ..stage7d.measure import digest
from ..stage17 import TARGETS
from ..stage17.check import sources
from . import HERE, DEV, WIDTHS
from .__main__ import validate
from .hold.oracle import trace
from .limits import exact, losses
from .paired import EXTRA
from .projects import setup


class Narrow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((HERE/"results.json").read_bytes())

    def test_completions(self):
        for w, n in ((3, 2), (4, 2), (9, 8)):
            for pattern in product("01x", repeat=w):
                word = "".join(pattern)
                values = []
                for holes in product("01", repeat=word.count("x")):
                    bits = iter(holes)
                    x = int("".join(next(bits) if c == "x" else c for c in word), 2)
                    if x >= 1 << (w-1):
                        x -= 1 << w
                    limit = 1 << (n-1)
                    y = min(limit-1, max(-limit, x))
                    values.append(f"{y%(1<<n):0{n}b}{int(x!=y)}")
                want = "".join(b[0] if len(set(b)) == 1 else "x" for b in zip(*values, strict=True))
                self.assertEqual(exact(word, n), want, word)

    def test_what_is_known(self):
        for w, n in WIDTHS:
            row = self.data["limits"]["cases"][f"XNarrow_W{w}_N{n}"]
            self.assertEqual(row["conservative"], losses(patterns(w), n))
            self.assertGreater(row["conservative"]["bits"], 0)
            for fmt in TARGETS:
                self.assertEqual(row["after"][fmt]["flops"], 0)
                self.assertEqual(row["after"][fmt]["depth"], {9: 2, 13: 6, 26: 8}[w])

    def test_archive(self):
        self.assertEqual(digest(HERE/"results.json"),
                         "cb25c2dff2902fbcdb47bcb0ce47de341c42d8e6fb9435a7e5471800db73d033")
        validate(self.data)
        for key, expected in (("compiler", DEV), ("current", digest(CURRENT)), ("before", digest(BEFORE))):
            self.assertEqual(self.data["tools"][key], expected)
        for top, arms in self.data["projects"].items():
            for mode, row in arms.items():
                with TemporaryDirectory() as folder:
                    case = setup(Path(folder), top, mode)
                    self.assertEqual(sources(Path(folder)), row["sources"])
                    self.assertEqual(row["fault"]["first"], list(case.faults["wrap"][3]))
                    self.assertEqual(row["samples"], len(case.rows))
                    self.assertEqual(row["engines"]["orc"], "E_TARGET" if top == "Conv" else "passed")

    def test_regression(self):
        damaged = deepcopy(self.data)
        damaged["projects"]["Fft4"]["only"]["hardware"]["sv"]["cells"] += 48
        with self.assertRaisesRegex(ValueError, "FFT regression"):
            validate(damaged)

    def test_first_attempts(self):
        case, counts = trace(width=12, extra=EXTRA)
        pair = self.data["paired"]
        self.assertEqual(pair["counts"], counts)
        self.assertEqual(pair["vectors"], sha256(vectors_text(case).encode()).hexdigest())
        for mode in ("direct", "library"):
            record = pair["cases"][mode]
            self.assertEqual(record["source"], digest(HERE/"paired"/(mode+".xdl")))
            self.assertEqual(record["fixes"], 0)
            self.assertEqual(record["engines"], {"interpreter": "passed", "orc": "passed"})
            self.assertEqual(set(record["cost"]), set(TARGETS))
