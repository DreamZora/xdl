"""Independent N0 trace identity and internal tap landmarks."""
import unittest
from hashlib import sha256
import json
from pathlib import Path

from ..oracle import trace, unpack
from .oracle import CLEAR, INPUTS, OUTPUTS, vectors


class FullOracleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = list(vectors())

    def test_n0_stimulus_and_results(self):
        samples = list(trace())
        self.assertEqual(len(self.rows), 1740)
        text = ""
        launches = pulses = completed = resets = 0
        prev = CLEAR
        for sample, low, high in zip(samples, self.rows[::2], self.rows[1::2], strict=True):
            self.assertEqual(low["inputs"], dict(high["inputs"], clk=0))
            self.assertEqual(high["inputs"]["clk"], 1)
            self.assertEqual(low["expect"], prev if sample.rst_n else CLEAR)
            prev = high["expect"]
            pins = high["inputs"]
            self.assertEqual(set(pins), set(INPUTS))
            self.assertEqual(set(prev), set(OUTPUTS))
            text += (f"{pins['rst_n']} {pins['start']} "
                     f"{pins['a_in']:032x} {pins['b_in']:032x}\n")
            sample.check(prev["done"], unpack(prev["c_buf"], 32))
            launches += pins["start"]
            pulses += prev["done"]
            completed += int(sample.rst_n and sample.cycle == 15)
            resets += 1 - pins["rst_n"]
        # random9 is reset just after done, before the last element commits.
        self.assertEqual((launches, pulses, completed, resets), (55, 54, 53, 3))
        reference = Path(__file__).resolve().parents[3] / "docs/measurements/tiny-tpu-n0.json"
        expected = json.loads(reference.read_text())["replay"]
        self.assertEqual(sha256(text.encode()).hexdigest(), expected["stimulus_sha256"])

    def test_diagonals_and_retained_weights(self):
        # First matrix is -I; entries of B increase from 1 to 16.
        edges = [r["expect"] for r in self.rows[3:34:2]]
        self.assertEqual(unpack(edges[1]["dbg_weight"], 8)[::4], (1, 5, 9, 13))
        self.assertEqual(edges[4]["dbg_west"], 255)
        self.assertEqual(unpack(edges[5]["dbg_psum"], 32)[0], -1)
        self.assertEqual(unpack(edges[8]["dbg_psum"], 32)[12], -1)
        self.assertEqual(edges[8]["c_buf"], 0)
        self.assertEqual(unpack(edges[9]["c_buf"], 32)[0], -1)
        self.assertEqual(edges[14]["done"], 1)
        self.assertEqual(edges[14]["c_buf"] >> 480, 0)
        self.assertEqual(edges[14]["dbg_south"] >> 96, 2**32 - 16)
        self.assertEqual(unpack(edges[15]["c_buf"], 32)[15], -16)
        self.assertEqual(self.rows[35]["expect"]["dbg_weight"], edges[15]["dbg_weight"])
        self.assertEqual(unpack(self.rows[37]["expect"]["dbg_weight"], 8)[4:8], (0, 6, 7, 8))
