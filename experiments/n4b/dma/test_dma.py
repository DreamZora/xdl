from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from ...r6c.protocol import check
from ...stage6a.oracle import vectors_text
from .audit import check as audit
from .faults import FAULTS, violations
from .vectors import suite


class TestDma(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.starts = suite()

    def test_jobs(self):
        stats = audit(self.rows, self.starts)
        for name in ("retry_after_read", "retry_after_write", "recovery", "final_b_error"):
            job = stats[name]
            self.assertEqual([job[k] for k in ("transfers", "stores", "responses", "written")],
                             [486, 175, 55, 875])
        self.assertEqual(stats["read_fault"]["transfers"], 0)
        self.assertEqual(stats["write_fault"]["written"], 16)
        self.assertEqual(stats["cancel_compute"]["stores"], 16)
        self.assertEqual(stats["cancel_write"]["written"], 8)
        self.assertEqual(stats["final_b_error"]["memory_sha256"], stats["recovery"]["memory_sha256"])
        self.assertEqual(sum(post["done"] and not pre["done"] for _, post, pre in self.rows), 3)
        self.assertEqual(sum(post["error"] and not pre["error"] for _, post, pre in self.rows), 9)

    def test_protocol_and_damage(self):
        stats = check(self.rows)
        self.assertEqual(stats["cancelled"], {"read": 1, "write": 1})
        self.assertEqual(stats["handshake_order"], dict(aw_first=66, together=120, w_first=36))
        for index, (pins, post, pre) in enumerate(self.rows):
            if pre["wstrb"] == 7 and pins["wready"]:
                break
        else:
            self.fail("missing tail write")
        for key, reason in (("mask", "unexpected byte"), ("done", "early completion")):
            damaged = self.rows.copy()
            damaged[index] = ((pins, post, pre | dict(wstrb=15)) if key == "mask"
                              else (pins, post | dict(done=1), pre))
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, reason):
                audit(damaged, self.starts)

    def test_negative_archive(self):
        report = json.loads(Path(__file__).with_name("faults.json").read_text())
        for name, (_, _, fault) in FAULTS.items():
            self.assertEqual(report["edits"][name]["first_difference"], list(fault))
            n, _, pin, want, got = fault
            self.assertEqual(self.rows[n-1][1][pin], want)
            self.assertNotEqual(want, got)
        for pin, trace in violations(self.rows, self.starts):
            self.assertEqual(report["peer"][pin]["vectors_sha256"],
                             sha256(vectors_text(SimpleNamespace(vectors=trace)).encode()).hexdigest())
            with self.assertRaisesRegex(ValueError, f" {pin}:"):
                check(trace)
