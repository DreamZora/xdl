"""Check the archived controls and regenerate the inputs without a compiler."""
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import cases
from .__main__ import report


class TimingScale(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = json.loads(Path(__file__).with_name("results.json").read_text())
        cls.baseline = json.loads(Path(__file__).with_name("baseline.json").read_text())

    def test_paired_controls_inputs_and_sample_counts(self):
        record = self.record
        binaries = record["binaries"]
        self.assertEqual(set(binaries), {"base", "repeat", "candidate"})
        self.assertEqual(binaries["base"], binaries["repeat"])
        self.assertNotEqual(binaries["base"], binaries["candidate"])
        self.assertEqual(self.baseline["binaries"], {k: binaries[k] for k in ("base", "repeat")})
        self.assertEqual(set(record["cases"]), {"deep", "n4b"})
        for kind, result in record["cases"].items():
            with TemporaryDirectory() as tmp:
                _, expected, stats = cases(Path(tmp)/kind, kind, archived=True)
            self.assertEqual(result["inputs"], stats)
            before = self.baseline["cases"][kind]
            self.assertEqual(before["inputs"], stats)
            self.assertEqual(before["timing"]["base"], result["timing"]["edit"])
            self.assertEqual(len(expected), 4094 if kind == "deep" else 43364)
            keys = product(binaries, ("cold", "warm"), ("edit", "failure", "repair", "report"))
            samples = result["samples"]
            self.assertEqual(set(samples), {"/".join(key) for key in keys})
            for label, rows in samples.items():
                full = label.endswith("/report")
                self.assertEqual(len(rows), 9 if full else 101)
                for row in rows:
                    self.assertEqual(len(row), 3 if full else 2)
                    self.assertTrue(0 < row[1] < 3 << 20)
                    self.assertGreater(row[0], 0)
                    if full:
                        self.assertGreater(row[2], row[0])

    def test_first_failure_and_report_identity(self):
        deep = self.record["cases"]["deep"]
        n4b = self.record["cases"]["n4b"]
        conflict = deep["diagnostics"]["all"]
        self.assertEqual(conflict["instance"], deep["inputs"]["fault"])
        self.assertEqual(conflict["code"], "E_TIMING_CONFLICT")
        self.assertEqual(conflict["primary"]["file"], "last.xdlt")
        self.assertEqual(conflict["secondary"]["file"], "clock.xdlt")
        guard = n4b["diagnostics"]
        self.assertEqual(guard["base"], guard["repeat"])
        self.assertEqual(guard["candidate"]["primary"], guard["base"]["primary"])
        self.assertEqual(guard["candidate"]["instance"], n4b["inputs"]["fault"])
        self.assertIn("65537 paths, 2491349 bytes", guard["candidate"]["message"])
        self.assertEqual(guard["candidate"]["code"], "E_LIMIT")
        self.assertEqual(deep["timing"]["edit"]["sha256"],
                         "3ed35a70e3bcf322a859e7cb434e782c1861eafc65a1d285f589b01096b27260")
        self.assertEqual(n4b["timing"]["edit"]["sha256"],
                         "485c1e82b855d0bddcb1d4de2be0d47661128c6995b8a82a394696856adda725")


class Checker(unittest.TestCase):
    def test_checker_rejects_reordered_paths_and_missing_checks(self):
        item = dict(instance="Top.b", definition="Leaf", sources=[], port="clk", root_port="clk")
        data = dict(clock_bindings=[item], level="L0", sta="not_run",
                    clocks=[dict(port="clk", period_ns="10")])
        report(data, [("Top.b", "Leaf")])
        with self.assertRaisesRegex(ValueError, "Top.a"):
            report(data, [("Top.a", "Leaf")])
        item["definition"] = "L0"
        with self.assertRaisesRegex(ValueError, "Top.b"):
            report(data, [("Top.b", "L0")])


if __name__ == "__main__":
    unittest.main()
