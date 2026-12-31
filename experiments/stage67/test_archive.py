import json
from hashlib import sha256
from unittest import TestCase

from xumi_tools.project.manifest import digest
from . import Calendar, HERE, MODES, SOURCE, ledger, lines, vectors
from .__main__ import FAULTS, FILES


class Policies(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = json.loads((HERE/"results.json").read_text())

    def test_calendar(self):
        for mode, name in MODES.items():
            events, losses = vectors(mode)
            result = self.archive[name]
            self.assertEqual(result["source"], digest(SOURCE))
            self.assertEqual(len(events), result["events"])
            self.assertEqual(losses, result["losses"])
            self.assertTrue(all(losses[str(p)] for p in range(14)))
            self.assertEqual(sha256(lines(i for i, _ in events).encode()).hexdigest(), result["inputs"])
            rows, stats = ledger(events, [o for _, o in events])
            self.assertEqual(sha256(lines(rows).encode()).hexdigest(), result["tickets"])
            self.assertEqual(stats, result["stats"])
            self.assertGreater(stats["total_wraps"], 8)
            self.assertGreater(stats["serial_wraps"], 8)
            # Same ninth ticket has two possible histories in both unretained policies.
            for last in (rows[-10], rows[-1]):
                self.assertEqual(bool(last["uncertain"]), mode != 1)
                self.assertEqual(bool(last["closed"]), mode != 2)
                self.assertEqual(bool(last["abandoned"]), mode == 3)
            self.assertEqual([bool(rows[i]["effect"]) for i in (-10, -1)], [mode == 1, True])

    def test_acceptance(self):
        for mode, counts in ((1, (117,117,117)), (2, (124,118,120)), (3, (123,91,99))):
            stats = self.archive[MODES[mode]]["stats"]
            self.assertEqual((stats["accepted"], stats["completed"], stats["applied"]), counts)

    def test_source_faults(self):
        self.assertEqual(self.archive.keys(), set(MODES.values()) | FAULTS.keys())
        for name, event in zip(FAULTS, (3153, 38, 7122, 3257, 22), strict=True):
            report = self.archive[name]
            self.assertEqual(report["first"]["event"], event)
            self.assertNotEqual(report["first"]["actual"], report["first"]["expected"])
            self.assertEqual(report["inputs"], self.archive[MODES[report["mode"]]]["inputs"])
            self.assertGreater(report["differences"], 0)

    def test_all_formats(self):
        for row in self.archive.values():
            self.assertEqual(row["hardware"].keys(), FILES.keys())
            for result in row["hardware"].values():
                raw, synthesized = result["warmup"]
                self.assertEqual(raw, row["warmup"])
                self.assertEqual(synthesized, raw[:-2]+"00" if row["mode"] == 1 else raw)

    def test_unknown_is_sticky(self):
        for mode in (2, 3):
            cal = Calendar(mode=mode, pos=5, issued=1, applied=1)
            pins = dict(rx_clk=1, tx_clk=1, tx_rst=0, rx_rst=0, offer=1, take=1,
                        freeze=0, give_up=1, lost=1)
            cal.advance(pins)
            for _ in range(8):
                cal.advance(pins)
                cal.advance(dict(pins, lost=0, give_up=0))
                self.assertEqual(cal.pos, -1)
                self.assertEqual(cal.applied, 1)
            cal.advance(dict(pins, lost=0))
            self.assertEqual(cal.pos, 6 if mode == 3 else -1)
