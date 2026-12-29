"""Missing cells, lost evidence and invisible writes cannot become successful results."""
import unittest

from ..stage66replay import bits, packed
from . import HERE, audit, load, raw_read


class Models(unittest.TestCase):
    def setUp(self):
        self.record = load(HERE / "results.json")
        self.meta = load(HERE.parent / "release/build.json")["package"]

    def test_original_compiler_and_evidence(self):
        audit(self.record, self.meta["compiler"], version=self.meta["version"])
        with self.assertRaisesRegex(ValueError, "different version"):
            audit(self.record, self.meta["compiler"], version="0.0.0")
        with self.assertRaisesRegex(ValueError, "different compiler"):
            audit(self.record, "0"*64)

    def test_patched_release_satisfies_same_contract(self):
        audit(load(HERE / "results-1.0.1.json"),
              "435753679542f7fb3eb21c759107b3742413fc41352154c8e3b70876067e2e4f", version="1.0.1")

    def test_missing_pin_and_blackbox_guard(self):
        routed = self.record["dual"]["routed"]
        routed["active"]["SB_IO"] -= 1
        with self.assertRaisesRegex(ValueError, "pin, clock"):
            audit(self.record, self.meta["compiler"])
        routed["active"]["SB_IO"] += 1
        routed["disabled"] = ""
        with self.assertRaisesRegex(ValueError, "missing model"):
            audit(self.record, self.meta["compiler"])

    def test_recovery_and_hidden_repeat(self):
        ram = self.record["masked"]
        ram["restored"] = ram["faults"]["bitstream"]
        with self.assertRaisesRegex(ValueError, "pin replay"):
            audit(self.record, self.meta["compiler"])
        ram["restored"] = ram["cold"]["trace"]
        runs = self.record["dual"]["physical"]["runs"]
        self.assertEqual(runs["repeat"]["outputs_sha256"], runs["normal"]["outputs_sha256"])
        runs["repeat"] = runs["normal"]
        with self.assertRaisesRegex(ValueError, "incomplete dual-clock"):
            audit(self.record, self.meta["compiler"])


class BeforePacking(unittest.TestCase):
    def test_colliding_first_read_holds_unknown_until_next_read(self):
        rows = [dict(inputs=dict(rx_clk=v, read_en=1, address=4)) for v in (0, 1, 0, 1)]
        writes = {2: [4, 17]}
        x, zeros, actual = "x"*16, "0"*16, bits(packed(17), 16)
        raw = "\n".join([x, x, x, actual])
        recovered = "\n".join([x, zeros, zeros, actual])
        result = raw_read(rows, writes, raw, recovered)
        self.assertEqual(result["first"], dict(address=4, event=2))
        self.assertEqual(result["unwritten_reads"], 1)
        self.assertEqual(result["raw_differences"], 2)
        with self.assertRaisesRegex(ValueError, "unpacked read differs at 2"):
            raw_read(rows, writes, recovered, recovered)
        with self.assertRaisesRegex(ValueError, "configured read differs at 2"):
            raw_read(rows, writes, raw, raw)
        with self.assertRaisesRegex(ValueError, "external or RAM control mismatch"):
            raw_read(rows, writes, "1" + raw, "0" + recovered)
        with self.assertRaises(ValueError):
            raw_read(rows, writes, raw.splitlines()[0], recovered)
