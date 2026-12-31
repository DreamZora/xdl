"""Verify the package lock, route provenance and boundary without FPGA tools."""
from hashlib import sha256
import json
from unittest import TestCase

from extensions.ice40.product.engine import location
from extensions.ice40.product.engine.driver import check_period, load
from extensions.ice40.product.nextpnr.library import TIMING
from xumi_tools.extensions import resolve
from .__main__ import CONTRACT, HERE, PACKAGE, ROOT, archive, digest


class Replay(TestCase):
    def setUp(self):
        self.row = json.loads((HERE/"results.json").read_bytes())

    def test_package(self):
        lock = resolve([PACKAGE], base=ROOT).lock()["packages"]["ice40.product"]
        self.assertEqual(lock["files"], self.row["files"])
        self.assertEqual(self.row["contract"], digest(CONTRACT))
        db = json.loads((HERE.parent/"stage53db/results.json").read_bytes())["tools"]
        for name, key in (("nextpnr/up5k.patch", "patch"), ("nextpnr/library.py", "generator")):
            self.assertEqual(self.row["files"][name], db[key])
        self.assertEqual(load(CONTRACT.read_bytes())["timing_sha256"], TIMING)

    def test_deliveries_match_prior_measurements(self):
        old_map = archive("stage52mapping")
        old_route = archive("stage53dsp")
        mapped = self.row["mapped"]
        self.assertEqual(set(mapped), {"umul-hard", "umul-logic", "smul-hard", "smul-logic"})
        for name, row in mapped.items():
            self.assertEqual(row["cells"], old_map[name]["cells"])
            self.assertEqual(row["backend"], old_map[name]["backend"])
            self.assertEqual(self.row["files"]["up5k.toml"], old_map[name]["profile"])
        self.assertEqual(set(old_route), set(self.row["routes"]))
        self.assertEqual(len(old_route), 30)
        for key, row in old_route.items():
            self.assertEqual(mapped[key.split("/")[0]+"-hard"]["netlist"], row["input"])
            self.assertEqual(row["status"], "violated" if row["layout"] == "auto" else "met")
            expected = dict(row, target=self.row["contract"])
            data = (json.dumps(expected, sort_keys=True, indent=2)+"\n").encode()
            self.assertEqual(sha256(data).hexdigest(), self.row["routes"][key])

    def test_project_owns_positions_and_budget(self):
        raw = CONTRACT.read_bytes()
        cfg = load(raw)
        old = load((HERE.parent/"stage53dsp/product.toml").read_bytes())
        self.assertEqual(cfg["placement"], [location(old["placement"], i) for i in range(33)])
        self.assertNotIn("placement", load(raw.partition(b"[placement]")[0]))
        changed = load(raw.replace(b"20000", b"19999"))
        self.assertEqual(changed["period_ps"], 19999)
        with self.assertRaisesRegex(ValueError, "50 MHz"):
            check_period(changed["period_ps"], signed=True)
        for bad in (raw.replace(b"X1/Y5/lc0", b"X2/Y5/lc0"),
                    raw.replace(b'"X1/Y5/lc0", ', b""),
                    b'signed_bypass_max_mhz = 100\n'+raw,
                    b'device = "up5k"\n'+raw):
            with self.assertRaises(ValueError):
                load(bad)
