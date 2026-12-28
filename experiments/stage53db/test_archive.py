"""Offline checks of the published mode matrix and rejected inputs."""
from decimal import Decimal
import json
import tempfile
from unittest import TestCase

from ..stage7d.measure import digest
from .__main__ import HERE, PRODUCT
from .audit import parse_sdf
from .library import CHIP, ICE, NEXT, TIMING, extract, parameters, slow


class ArchiveTest(TestCase):
    def test_versions(self):
        result = json.loads((HERE/"results.json").read_bytes())
        tools = result["tools"]
        self.assertEqual((tools["chipdb"], tools["nextpnr_revision"], tools["icestorm_revision"],
                          tools["timings"]), (CHIP, NEXT, ICE, TIMING))
        self.assertEqual(tools["patch"], digest(HERE/"up5k.patch"))
        self.assertEqual(tools["generator"], digest(HERE/"library.py"))
        self.assertEqual(set(result["rejects"]), {"mixed","device","clock","unknown","falling"})

    def test_matrix(self):
        cases = json.loads((HERE/"results.json").read_bytes())["cases"]
        old = json.loads((PRODUCT/"results.json").read_bytes())["cases"]
        self.assertEqual(len(cases), 10)
        for sign in ("U","S"):
            expected = old[sign.lower()+"mul/rtlil/dsp"]["hashes"]
            for mode, stages in [("16X16_BYPASS",0),("8X8_BYPASS",0),("16X16_IM_BYPASS",2),
                                 ("16X16_ALL_PIPELINE",3),("8X8_ALL_PIPELINE",2)]:
                case = cases[f"SB_MAC16_MUL_{sign}_{mode}"]
                wide = mode.startswith("16X16") and sign == "S"
                if mode == "16X16_BYPASS":
                    self.assertTrue(case["untouched"])
                    self.assertEqual(case["asc"], expected["test.asc"])
                self.assertTrue(case["fixed_interconnect"])
                self.assertEqual(case["added_stages"], stages)
                self.assertEqual(case["vectors"], 65536)
                self.assertEqual(case["expected"], expected["expected.hex"])
                self.assertEqual(case["stock"], "fallback" if stages else "uncovered")
                for tag in ("replay","fresh"):
                    r = case[tag]
                    self.assertEqual(r["period_ps"]+r["slack_ps"], 20000)
                    self.assertIn(r["ceil_ps"]-r["period_ps"], (0,1))
                    if stages:
                        self.assertEqual(r["scope"], "boundary_only")
                        self.assertEqual(r["arrivals"], 48 if wide else 32)
                        self.assertEqual(r["setuphold"], 64 if wide else 32)
                        self.assertEqual(r["sdf_arcs"], 32)
                    else:
                        self.assertEqual(r["scope"], "combinational")
                        self.assertEqual(r["arrivals"], 16)
                        self.assertEqual(r["paths"], 280 if wide else 204)
                        self.assertEqual(r["ceil_ps"] > 20000, tag == "replay")

    def test_incomplete_or_unknown(self):
        self.assertEqual(slow("-20:-30:-55.99"), Decimal("-55.99"))
        with self.assertRaises(ValueError):
            extract("SB_MAC16_MUL_U_16X16_BYPASS", ["IOPATH A[0] O[0] 1:2:3 2:3:4"])
        with self.assertRaises(ValueError):
            extract("SB_MAC16_MUL_S_8X8_ALL_PIPELINE", [])
        with self.assertRaises(ValueError):
            parameters(1 << 25)

    def test_parameter_order(self):
        cfg = parameters(int("0010000010000001000000000", 2))
        self.assertEqual({k:v for k,v in cfg.items() if v},
                         dict(MODE_8x8=1, TOPOUTPUT_SELECT=2, BOTOUTPUT_SELECT=2))

    def test_duplicate_arc(self):
        with tempfile.TemporaryDirectory() as tmp:
            from pathlib import Path
            file = Path(tmp)/"bad.sdf"
            file.write_text("(TIMESCALE 1ps)\n(INSTANCE x)\n"+"(IOPATH A_0 O_0 (1:1:1) (1:1:1))\n"*2)
            with self.assertRaisesRegex(ValueError, "ambiguous SDF data arc"):
                parse_sdf(file)
