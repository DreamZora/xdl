"""Check the archived observations without invoking any external tools."""
import hashlib
import itertools
import json
from pathlib import Path
import tomllib
import unittest


class XC7Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads(Path(__file__).with_name("results.json").read_text())
        cls.binding = tomllib.loads(Path("extensions/xilinx/xc7/package.toml").read_text())["bindings"]["mux"]
        cls.expected = "".join(str(int(bool(mask & (1 << sel))))
                               for sel in range(4) for mask in range(16))

    def test_original_failure_and_recovery(self):
        top = Path("examples/stage54other/StatusMux.xum").read_bytes()
        initial = top.replace(b"index", b"channel")
        self.assertEqual(hashlib.sha256(initial).hexdigest(), self.report["initial_source_sha256"])
        self.assertIn("channel (reserved word)", self.report["initial_error"])
        self.assertEqual(self.report["cells_sha256"], self.binding["model_sha256"])
        self.assertEqual(self.report["simulation"], dict(checked=64, samples=64, status="ok", engine="interpreter"))
        self.assertEqual(self.report["verify"], dict(status="passed", cases=64))
        self.assertTrue(self.report["restored"])

    def test_distinguish_function_from_wiring(self):
        self.assertEqual(self.report["model"], self.expected)
        self.assertEqual(self.report["bound"], self.expected)
        for name, order, wrong in (("synthesis", (0, 1, 2, 3, 4, 5), []),
                                   ("compensated", (0, 2, 1, 3, 5, 4), ["I1", "I2", "I4", "I5"])):
            net = self.report[name]
            self.assertEqual(net["trace"], self.expected)
            self.assertEqual(net["cell"], "LUT6")
            self.assertEqual(net["INIT"], self.expected[::-1])
            self.assertEqual(net["O"], "active")
            pins = ["flags[0]", "flags[1]", "flags[2]", "flags[3]", "index[0]", "index[1]"]
            self.assertEqual(net["pins"], {f"I{i}": pins[j] for i, j in enumerate(order)})
            self.assertEqual(net["miswired"], wrong)

    def test_each_single_swap(self):
        self.assertEqual(len(self.report["swaps"]), 15)
        for a, b in itertools.combinations(range(6), 2):
            row = self.report["swaps"][f"I{a}_I{b}"]
            observed = []
            for address in range(64):
                bits = list(f"{address:06b}"[::-1])
                bits[a], bits[b] = bits[b], bits[a]
                observed.append(bits[int(bits[5] + bits[4], 2)])
            self.assertEqual(row["trace"], "".join(observed))
            misses = [i for i in range(64) if observed[i] != self.expected[i]]
            self.assertEqual(len(misses), 16)
            self.assertEqual(row["mismatches"], len(misses))
            self.assertEqual(row["first_address"], misses[0])
            self.assertIn(row["verify_case"], range(64))
