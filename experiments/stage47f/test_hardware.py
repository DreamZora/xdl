"""Reconstruct the complete pin logs and retain distinctions among physical results."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.project import digest
from ..stage30c.measure import load
from . import MODES, prepare
from .hardware import HERE, READ, SYNTH, check, observations
from .route import pinout
from .traffic import rows


def trace(values):
    return "".join(f"{n} {edge} "+"{codes:04x} {mirror:04x} {preview:03x} {ready:x} {saved:04x}\n".format(**out)
                   for n, edge, out in observations(values))


class Hardware(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = load(HERE/"hardware.json")
        cls.cases = cls.report["cases"]

    def test_every_sample_and_format(self):
        self.assertEqual(set(self.cases), set(MODES))
        self.assertEqual(self.report["bench"], digest(HERE/"bench.sv"))
        self.assertEqual(self.report["synth"], SYNTH)
        self.assertEqual(len({c["lock"] for c in self.cases.values()}), 4)
        with TemporaryDirectory() as tmp:
            for mode, case in self.cases.items():
                work = Path(tmp)/mode
                prepare(work, mode)
                self.assertEqual(digest(work/"rows.jsonl"), case["oracle"])
                expected = rows(mode)
                log = trace(expected)
                check(log, expected)
                self.assertEqual(len(log.splitlines()), case["samples"])
                self.assertEqual(case["samples"], 1297)
                self.assertEqual(case["formats"].keys(), READ.keys())
                for fmt, hw in case["formats"].items():
                    with self.subTest(mode=mode, fmt=fmt):
                        hx = hw["hx1k"]
                        digests = {hw["before"], hw["after"], hx["mapped_trace"], hx["decoded_trace"]}
                        self.assertEqual(digests, {sha256(log.encode()).hexdigest()})

    def test_shared_logic_and_isolated_state(self):
        for fmt in READ:
            base = self.cases["user"]["formats"][fmt]
            for mode in MODES:
                with self.subTest(mode=mode, fmt=fmt):
                    swapped = mode == "swap"
                    hw = self.cases[mode]["formats"][fmt]
                    cost, hx = hw["counts"], hw["hx1k"]
                    self.assertEqual((cost["flops"], cost["latches"]), (36, 0))
                    self.assertEqual((cost["comb_cells"], cost["comb_levels"]),
                                     (48, 2) if swapped else (30, 1))
                    self.assertEqual(hx["mapped"], dict(SB_DFFESR=36, SB_LUT4=36 if swapped else 32))
                    self.assertEqual(hx["packed"], dict(SB_IO=82, SB_GB=4, ICESTORM_LC=74 if swapped else 70))
                    self.assertEqual(hx["bitstream"] != base["hx1k"]["bitstream"], swapped)

    def test_all_interstage_endpoints(self):
        names = {f"{bus}[{n}]" for bus, size in (("saved", 16), ("ready", 2)) for n in range(size)}
        pins = "".join(f"set_io {name} {pin}\n" for name, pin in pinout().items())
        for case in self.cases.values():
            for hw in case["formats"].values():
                hx = hw["hx1k"]
                self.assertEqual(hx["pcf"], sha256(pins.encode()).hexdigest())
                self.assertEqual(hx["model"], self.report["tools"]["model"])
                self.assertIn(hx["missing_rejected"], names)
                self.assertEqual(hx["endpoints_ps"], dict.fromkeys(names, 1596))
                self.assertEqual(hx["detail_ps"], dict.fromkeys(names, 1436))
                self.assertEqual(hx["period_ps"], max(hx["endpoints_ps"].values()))

    def test_reject_missing_wrong_phase_or_unexpected_output(self):
        good = rows("user")
        log = trace(good)
        for bad in ("", log.replace("1 1 ", "1 0 ", 1), trace(rows("swap")), log+"1 1 0 0 0 0 0\n"):
            with self.assertRaises(ValueError):
                check(bad, good)
