"""Offline checks on reachable observations, directions, cost, and seeded errors."""
from collections import deque
from hashlib import sha256
from itertools import product
import json
import unittest

from . import DEPTHS, FORMS, HERE, SOURCE, events, oracle


class Stability(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = json.loads((HERE / "results.json").read_bytes())
        cls.cases = data["cases"]
        cls.bench = data["bench"]

    def test_reference_and_reachable_transitions(self):
        # Independent checker using a physical history and the full input tuple.
        for n in DEPTHS:
            samples = list(events(n))
            prediction = list(oracle(n, samples))
            self.assertEqual(len(samples), 8 + 4 * (3*n - 1) * 2**(n+4))
            self.assertEqual(prediction[:6], ["x"] * 5 + ["0"])
            complete = set()
            held, window = None, deque(maxlen=n-1)
            previous = None
            for pins, expected in zip(samples, prediction, strict=True):
                clk, rst_n, sample, raw = pins
                if previous == 1 and not clk:
                    if held is not None:
                        complete.add((held, *window, rst_n, sample, raw))
                    if not rst_n:
                        held = 0
                        window.extend([0] * (n-1))
                    elif sample:
                        if all(s == raw for s in window):
                            held = raw
                        window.append(raw)
                self.assertEqual("x" if held is None else str(held), expected)
                previous = clk
            self.assertEqual(complete, set(product(range(2), repeat=n+3)))

    def test_coverage_and_cost(self):
        self.assertEqual([(r["form"], r["n"]) for r in self.cases],
                         [(form, n) for n in DEPTHS for form in FORMS])
        self.assertEqual(self.bench, sha256((HERE / "probe.v").read_bytes()).hexdigest())
        for row in self.cases:
            form, n = row["form"], row["n"]
            self.assertEqual(row["files"], {p.name: sha256(p.read_bytes()).hexdigest()
                                           for p in (SOURCE/form).glob("*.xdl")})
            expected = "".join(oracle(n, events(n)))
            raw = "".join("".join(map(str, line))+"\n" for line in events(n))
            self.assertEqual(row["pins"], sha256(raw.encode()).hexdigest())
            self.assertEqual(row["expected"], sha256(expected.encode()).hexdigest())
            self.assertEqual((row["events"], row["unknown"]), (len(expected), 5))
            self.assertEqual(row["ir"]["bits"], 5 if form == "explicit" else n)
            self.assertEqual(row["ir"]["instances"], n-1 if form == "generated" else 0)
            self.assertEqual(row["ir"]["definitions"], 2 if form == "generated" else 1)
            self.assertEqual(set(row["hardware"]), {"v", "sv", "rtlil", "gates"})
            for result in row["hardware"].values():
                self.assertEqual((result["before"], result["after"]), (len(expected), len(expected)))
                self.assertEqual(result["flops"], n)
                self.assertEqual(result["cells"]["$_SDFFE_NN0P_"], n)
                self.assertEqual(sum(result["cells"].values()), n + result["gates"])
                self.assertEqual(result["gates"], 2*n - 2)

    def test_faults(self):
        for row in self.cases:
            if row["n"] != 5:
                self.assertFalse(row["faults"])
                continue
            first = {"rising": 4, "inverted_reset": 2, "unstalled_vote": 14046,
                     "history": {"explicit": 118, "generated": 110, "packed": 902}[row["form"]]}
            self.assertEqual({k: f["first"] for k, f in row["faults"].items()}, first)
            for fault in row["faults"].values():
                self.assertGreater(fault["mismatches"], 0)
                self.assertNotEqual(fault["rtl"], row["hardware"]["v"]["export"])
