"""Offline evidence checks. Full hardware and RTL replay are separate commands."""
import json
from hashlib import sha256
import unittest

from ..stage33b.__main__ import digest
from ..stage36c import SOCKET, variant
from .bitstream import load_image
from .replay import FORMATS, HERE, MODES, SIZES, four_source


class Forwarding(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((HERE/"results.json").read_bytes())
        cls.control = json.loads((SOCKET/"results.json").read_bytes())["cases"]["new"]

    def test_control_and_source_map(self):
        self.assertEqual(self.data["default"], self.control)
        self.assertEqual(self.control["source_sha256"]["Ram.xdl"], sha256(variant("new", "mask").encode()).hexdigest())
        self.assertNotEqual(*self.data["compilers"].values())
        audit = self.data["audit"]
        self.assertEqual(audit["stale"], "E_STALE_MAP")
        self.assertNotEqual(audit["sha256"]["map.json"], audit["sha256"]["trial.json"])
        origins = dict(old_q="read_new", hit_q="read_new", data_q="wdata", mask_q="mask")
        self.assertEqual(set(audit["registers"]), origins.keys())
        for role, entry in audit["registers"].items():
            pos = entry["source"]
            line = variant("new", "mask").splitlines()[pos["line"]-1]
            self.assertEqual(line[pos["column"]-1:pos["end_column"]-1], origins[role])
            self.assertEqual(entry["msb"]+1, 1 if role == "hit_q" else 16)
            for fmt in FORMATS:
                self.assertEqual(entry[fmt]["name"], "xdl$cells$ram$"+role)

    def test_vectors(self):
        for name, value in self.data["benches"].items():
            self.assertEqual(value, digest(HERE/name))
        rows = self.data["known"]
        self.assertEqual([(r["width"], r["depth"]) for r in rows], list(SIZES))
        self.assertEqual([r["cycles"] for r in rows], [4102, 4106, 135682, 4114])
        for fmt in FORMATS:
            key = "trial."+fmt
            self.assertEqual(rows[2]["sha256"][key], self.data["audit"]["sha256"][key])

    def test_unknowns_and_fault(self):
        self.assertEqual(set(self.data["four"]), set(MODES))
        for mode, record in self.data["four"].items():
            self.assertEqual(record["sha256"]["Ram.xdl"], sha256(four_source(mode).encode()).hexdigest())
            self.assertEqual(record["cycles_per_format"], 1+5*4**8)
            for fmt in FORMATS:
                self.assertEqual(record["read_enable_fault"][fmt], dict(sample=2, expected="x", actual="0"))
                self.assertNotEqual(record["sha256"]["trial."+fmt], record["sha256"]["ref."+fmt])

    def test_configuration(self):
        self.assertEqual(len(load_image(self.data)), 32220)
        self.assertEqual(set(self.data["hardware"]), set(FORMATS))
        for row in self.data["hardware"].values():
            self.assertEqual(row["mapped"]["SB_RAM40_4K"], 1)
            self.assertEqual(sum(v for k, v in row["mapped"].items() if k.startswith("SB_DFF")), 106)
            self.assertEqual(row["mapped"]["SB_LUT4"], 132)
            self.assertEqual(row["routed"]["ICESTORM_LC"], 207)
            self.assertEqual(row["init_bits"], 4096)
            self.assertEqual(row["observations"], 2*row["cycles"]-1)
            self.assertEqual(row["site"], row["decoded"]["site"])
            self.assertGreaterEqual(row["fmax_MHz"]["achieved"], row["fmax_MHz"]["constraint"])
            for trace in (row["rtl"], row["mapped_sim"], row["routed_sim"], row["decoded"]["trace"]):
                self.assertEqual(trace, self.control["rtl"])

    def test_changed_image_is_detected(self):
        report = json.loads((HERE/"results.json").read_bytes())
        report["hardware"]["sv"]["decoded"]["sha256"]["ram.bin"] = "0"*64
        with self.assertRaisesRegex(ValueError, "configuration"):
            load_image(report)
