"""Offline regression for the contract, including failures of the checkers themselves."""
import json
from unittest import TestCase

from ..stage7d.measure import digest
from ..syntax.check import packed
from . import HERE, OUTPUTS, PROJECT, coverage, hardware, reference, scenarios
from .__main__ import FIRST


class SampleHub(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE/"results.json").read_bytes())
        cls.cases = reference.cases()

    def test_locked_source_and_binding(self):
        self.assertEqual(digest(PROJECT/"xumi.lock"), self.report["project"]["lock"])
        self.assertEqual({p.relative_to(PROJECT).as_posix(): digest(p) for p in PROJECT.rglob("*.xum")},
                         self.report["artifacts"]["sources"])
        bindings = self.report["project"]["bindings"]
        self.assertEqual({r["path"] for r in bindings}, {"codec/entry.xum"})
        self.assertEqual({r["local"] for r in bindings}, {"Format", "codec"})

    def test_all_inputs_and_counts(self):
        report = coverage.review(self.cases)
        for key, value in report.items():
            self.assertEqual(value, self.report[key])
        self.assertEqual(report["events"], 7938)
        self.assertEqual(report["cases"]["sweep"]["collisions"], 128)
        st = report["totals"]
        self.assertEqual((st["accepted"], st["applied"], st["discarded"]), (534, 514, 20))
        self.assertEqual((st["queries"], st["replies"], st["reply_cancelled"]), (832, 824, 8))

    def test_old_read_and_backpressure(self):
        pins = [r["expect"] for r in self.cases["directed"]]
        self.assertEqual([pins[i]["reply_value"] for i in range(20, 30, 2)],
                         [0, 0xa55a, 0xa544, 0x7744, 0x7744])
        self.assertEqual([pins[i]["updated_lanes"] for i in range(20, 28, 2)], [3, 1, 2, 0])
        self.assertEqual(pins[36]["updated_value"], 0xc0de)
        self.assertEqual([p["reply_value"] for p in pins[30:42]], [0x7744]*12)
        self.assertEqual(pins[42]["reply_value"], 0xc0de)

    def test_raw_storage_is_not_the_public_value(self):
        rows = self.cases["directed"]+self.cases["interrupt"]
        words = scenarios.physical_words(rows)
        self.assertEqual(words[20], "x"*16)
        for event, raw, visible, mask in ((183, 0xbeef, 0, 0), (191, 0xbe33, 0x33, 1),
                                          (249, 0xbe33, 0, 0)):
            self.assertEqual(words[event], f"{raw:016b}")
            q = rows[event]["expect"]
            self.assertEqual((q["reply_value"], q["reply_lanes"]), (visible, mask))
        self.assertEqual(sum("x" in word for word in words), 55)

    def test_illegal_source_retraction(self):
        rows = reference.interrupt()
        n = next(i for i, r in enumerate(rows) if r["inputs"]["reading"] == 0xbabe
                 and r["inputs"]["sensor_clk"])
        rows[n+1]["inputs"]["reading"] ^= 1
        with self.assertRaisesRegex(ValueError, "withdrew a blocked sample"):
            coverage.check(rows)

    def test_replay_rejects_an_x_or_lost_tail(self):
        event = self.cases["directed"][20]
        line = packed(OUTPUTS, event["expect"])
        with self.assertRaisesRegex(ValueError, "unknown"):
            hardware.compare([event], line[:-1]+"x\nPASS\n")
        with self.assertRaisesRegex(ValueError, "truncated"):
            hardware.compare([event], line+"\n")
        self.assertIsNone(hardware.compare([event], line[:-16]+"x"*16+"\nPASS\n", ["x"*16]))
        with self.assertRaisesRegex(ValueError, "unguarded"):
            hardware.compare([event], line+"\nPASS\n", ["x"*16])

    def test_archive_matrix(self):
        self.assertEqual(set(self.report["faults"]), set(FIRST))
        self.assertEqual(len(self.report["hardware"]), 28)
        for target in hardware.FILES:
            normal = self.report["hardware"][f"normal/{target}"]
            self.assertEqual(normal["mapped_cells"]["by_clock"], {"host_clk": 204, "sensor_clk": 99})
            for phase in ("raw", "mapped"):
                self.assertEqual(normal[phase], self.report["events"])
                self.assertEqual(self.report["hardware"][f"unguarded/{target}"][phase], 252)
                for fault, values in FIRST.items():
                    record = self.report["faults"][fault]
                    self.assertEqual(record["first"], dict(zip(("event", "pin", "expected", "actual"), values)))
                    self.assertEqual(record["lock"], "E_LOCK")
                    self.assertEqual(self.report["hardware"][f"{fault}/{target}"][phase], record["first"])
