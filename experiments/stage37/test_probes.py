"""Audit recorded pin samples and probe identity without fetching models."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import HERE, MODELS, verified
from .checks import ADDER, CLOCK, IO, PARAMETERS, check, check_guards, ram_word


class Probes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((HERE/"results.json").read_bytes())

    def test_pins_and_identities(self):
        self.assertEqual(self.data["models"].keys(), MODELS.keys())
        for release, observed in self.data["models"].items():
            self.assertEqual(observed["commit"], MODELS[release]["commit"])
        for name, sha in self.data["files"].items():
            payload = (HERE.parent/name).read_bytes()
            self.assertEqual(verified(payload, sha, name), payload)
            with self.assertRaisesRegex(ValueError, "unrecognized input"):
                verified(payload+b" ", sha, name)

    def test_carry_observations_and_fault(self):
        for data in self.data["models"].values():
            raw = ["z0", "z1", "z1", "z0", "z1", "z0", "z0", "z1"]
            self.assertEqual(data["raw"]["carry"], check(ADDER, raw, known=raw))
            self.assertEqual(data["fixed"]["carry"], check(ADDER, ADDER))
            wrong = ADDER[:4]*2
            self.assertEqual(data["tied_low"], check(ADDER, wrong, known=wrong))
            self.assertEqual(data["tied_low"]["first"]["index"], 4)

    def test_static_and_changing_drive(self):
        for data in self.data["models"].values():
            for variant, zero in [(data["raw"], "0xxxx"), (data["fixed"], "00000"),
                                  (data["single_block"]["input"], "00xxx"),
                                  (data["single_block"]["output"], "0x000")]:
                trace = [zero, *IO[1:]]
                self.assertEqual(variant.get("io", variant), check(IO, trace, known=trace))

    def test_unmodeled_cells(self):
        for data in self.data["models"].values():
            raw = data["raw"]
            self.assertEqual(raw["clock"], ["Unknown module type: DCCA"])
            self.assertEqual(raw["ram"], ["Unknown module type: TRELLIS_RAMW"])
            self.assertEqual(raw["parameters"], [f"parameter `{p}` not found" for p in PARAMETERS])
            declared = data["with_blackboxes"]
            self.assertEqual(declared["ram"], raw["ram"])
            self.assertEqual(declared["clock"], check(CLOCK, list("zzzz"), known=list("zzzz")))

    def test_adapter_wiring(self):
        data = self.data["adapter"]
        with TemporaryDirectory() as work:
            self.assertEqual(data["rejected"], check_guards(Path(work)))
        self.assertEqual(data["clock"], check(CLOCK, CLOCK))
        expected = [ram_word(i) for i in range(256)]
        self.assertEqual(len(set(expected)), 256)
        self.assertEqual(data["ram"], check(expected, expected))
        with self.assertRaisesRegex(ValueError, "at 1"):
            check(expected, [f"{i:08b}" for i in range(256)])

    def test_truncation_and_unexpected_unknown(self):
        for invalid in (IO[:-1], [*IO, IO[-1]], [*IO[:6], "11111", *IO[7:]], ["xxxxx", *IO[1:]]):
            with self.assertRaises(ValueError):
                check(IO, invalid, known=["0xxxx", *IO[1:]])
