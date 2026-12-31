"""Regenerate the plain source inventory and check the paired capacity evidence."""
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..timing_scale import cases


def load(name):
    return json.loads(Path(__file__).with_name(name+".json").read_text())


class Capacity(unittest.TestCase):
    def test_same_inputs_and_first_error(self):
        with TemporaryDirectory() as tmp:
            _, expected, inventory = cases(Path(tmp)/"n4b", "n4b", archived=True)
        before = load("baseline")["cases"]["n4b"]
        data = load("results")["cases"]["n4b"]
        self.assertEqual(len(expected), 43364)
        self.assertEqual(data["inputs"], inventory)
        self.assertEqual(data["inputs"], before["inputs"])
        self.assertEqual(data["evidence"], before["evidence"])
        error = data["evidence"]["failure"]
        self.assertEqual(error["code"], "E_LIMIT")
        self.assertEqual(error["instance"], inventory["fault"])
        self.assertIn("65537 paths, 2491349 bytes", error["message"])
        self.assertEqual(error["primary"], dict(file="ConvDma.xdl", line=64, column=14, end_column=20))
        self.assertEqual(data["evidence"]["report"]["sha256"],
                         "485c1e82b855d0bddcb1d4de2be0d47661128c6995b8a82a394696856adda725")

    def test_complete_pairs(self):
        data = load("results")
        self.assertEqual(data["binaries"]["base"], load("baseline")["binaries"]["base"])
        self.assertNotEqual(data["binaries"]["repeat"], data["binaries"]["candidate"])
        samples = data["cases"]["n4b"]["samples"]
        keys = product(("base", "repeat", "candidate"), ("cold", "warm"), ("edit", "failure", "repair"))
        self.assertEqual(set(samples), {"/".join(key) for key in keys})
        for rows in samples.values():
            self.assertEqual(len(rows), 101)
            self.assertTrue(all(time > 0 and 0 < peak < 3 << 20 for time, peak in rows))

    def test_library_reports_and_error(self):
        mapped = load("library")
        before, after = mapped["before"], mapped["after"]
        self.assertNotEqual(before.pop("compiler"), after.pop("compiler"))
        self.assertEqual(before, after)
        self.assertEqual(after["report"]["pins"], 43364)
        self.assertEqual(after["failure"], load("baseline")["cases"]["n4b"]["evidence"]["failure"])


if __name__ == "__main__":
    unittest.main()
