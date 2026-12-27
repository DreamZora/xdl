"""Offline stale target and incomplete report mutations."""
import gzip
import json
import unittest

from .__main__ import verify
from .review import summarize
from .route import HERE


class Review(unittest.TestCase):
    def setUp(self):
        self.d = json.loads(gzip.decompress((HERE/"uart.json.gz").read_bytes()))

    def test_switch(self):
        ecp5 = verify(HERE, "uart")
        hx = ecp5["uart_baseline"]
        self.assertEqual(ecp5["clocks"]["clk"]["registers"], hx["registers"])
        self.assertNotEqual(ecp5["target"]["device"], hx["device"])
        self.d["target"]["selected"]["device"] = hx["device"]
        with self.assertRaisesRegex(ValueError, "target selection"):
            summarize(self.d, "uart")

    def test_wrong_target(self):
        self.d["settings"]["arch.type"] = "hx1k"
        with self.assertRaisesRegex(ValueError, "wrong device"):
            summarize(self.d, "uart")

    def test_pin(self):
        self.d["io"]["tx"]["site"] = "M1"
        with self.assertRaisesRegex(ValueError, "pin assignment"):
            summarize(self.d, "uart")

    def test_unconstrained(self):
        self.d["report"]["fmax"].clear()
        with self.assertRaisesRegex(ValueError, "clock"):
            summarize(self.d, "uart")

    def test_path(self):
        self.d["report"]["critical_paths"].clear()
        with self.assertRaisesRegex(ValueError, "timing"):
            summarize(self.d, "uart")

    def test_wrong_source(self):
        self.d["mapping"]["definitions"]["UartTx"]["signals"]["phase"]["source"]["line"] += 1
        with self.assertRaisesRegex(ValueError, "source"):
            summarize(self.d, "uart")


class EarlyMcu(unittest.TestCase):
    def setUp(self):
        self.d = json.loads(gzip.decompress((HERE/"before-reset/seed41/mcu.json.gz").read_bytes()))

    def test_early_configuration(self):
        m = verify(HERE/"before-reset/seed41", "mcu")
        self.assertEqual(m["clocks"]["sys_clk"]["placed_status"], "FAIL")
        self.assertEqual(m["clocks"]["sys_clk"]["route_status"], "PASS")
        self.assertEqual(m["simulation"]["mapped"], m["simulation"]["firmware"])

    def test_wrong_seed_and_image(self):
        with self.assertRaisesRegex(ValueError, "seed"):
            summarize(self.d, "mcu", 67)
        self.d["mapping"]["images"]["DATA"] = self.d["mapping"]["images"]["CODE"]
        with self.assertRaisesRegex(ValueError, "image"):
            summarize(self.d, "mcu")

    def test_unwired_pad(self):
        self.d["io"]["gpio"]["wires"]["O"] = []
        with self.assertRaisesRegex(ValueError, "GPIO"):
            summarize(self.d, "mcu")

    def test_clock_source(self):
        self.d["generators"]["half"]["wires"]["CLKI"] = [0]
        with self.assertRaisesRegex(ValueError, "clock parent"):
            summarize(self.d, "mcu")

    def test_only_seed_changes_between_runs(self):
        original = verify(HERE/"before-reset/seed41", "mcu")
        second = verify(HERE/"before-reset/seed67", "mcu", 67)
        expected = original["tools"]
        args = expected["pnr"]
        args[args.index("--seed")+1] = "67"
        self.assertEqual(expected, second["tools"])
        self.assertEqual(original["hashes"]["mapped.json"], second["hashes"]["mapped.json"])
        self.assertEqual(original["images"], second["images"])
        self.assertEqual(original["simulation"], second["simulation"])
        self.assertNotEqual(original["hashes"]["physical.json"], second["hashes"]["physical.json"])

    def test_precise_pre_abc_register(self):
        clock = summarize(self.d, "mcu")["clocks"]["sys_clk"]
        reg, = clock["end"]["registers"]
        self.assertEqual((reg["instance"], reg["signal"], reg["bit"]),
                         ("R8Top.machine.cache.d0", "word1", 17))
        self.d["trace"]["debug.json"] = "0"*64
        with self.assertRaisesRegex(ValueError, "diagnostic mapping"):
            summarize(self.d, "mcu")

    def test_old_design_is_not_a_current_build(self):
        del self.d["before_reset_fix"]
        with self.assertRaisesRegex(ValueError, "RAM write inhibition"):
            summarize(self.d, "mcu")


class RepairedMcu(unittest.TestCase):
    def test_current_and_historical(self):
        result = verify(HERE, "mcu")
        old = verify(HERE/"before-reset/seed41", "mcu")
        self.assertFalse(result["before_reset_fix"])
        self.assertEqual(result["images"], old["images"])
        self.assertEqual(result["simulation"], old["simulation"])
        self.assertNotEqual(result["sv_sha256"], old["sv_sha256"])
        self.assertNotEqual(result["hashes"]["mapped.json"], old["hashes"]["mapped.json"])
        self.assertEqual(result["clocks"]["sys_clk"]["end"]["registers"][0]["instance"],
                         "R8Top.machine.cache.d1")
        self.assertEqual(result["clocks"]["io_clk"]["end"]["registers"][0]["bit"], 7)

    def test_missing_reset_gate(self):
        for key in ("SharedRam", "R8Top"):
            with self.subTest(unit=key):
                data = json.loads(gzip.decompress((HERE/"mcu.json.gz").read_bytes()))
                memory, = data["mapping"]["definitions"][key]["memories"].values()
                del memory["write"]["async_assertion"]
                with self.assertRaisesRegex(ValueError, "RAM write inhibition"):
                    summarize(data, "mcu")
