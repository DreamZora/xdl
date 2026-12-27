"""Freeze the master program, tail masks and observable task edges without a compiler."""
from hashlib import sha256
from types import SimpleNamespace
import unittest

from ...conv.reference import fixtures
from ...stage6a.oracle import vectors_text
from . import FINISH, GRAPH, TOP
from .host import FIRST, VECTORS, payloads, schedule


class TestHost(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.host = schedule()

    def test_stimulus(self):
        host = self.host
        self.assertEqual(host.launches, [384, 3603, 6820])
        self.assertEqual(GRAPH[TOP], {"engine": "ConvEngine"})
        self.assertEqual(len(host.rows), 6980)
        text = vectors_text(SimpleNamespace(vectors=host.rows))
        self.assertEqual(sha256(text.encode()).hexdigest(), VECTORS)

    def test_masks_and_order(self):
        for case, tail in zip(fixtures(), (7, 15)):
            writes = list(payloads(case, tail))
            self.assertEqual(len(writes), 82)
            self.assertEqual([(a, m) for a, _, m in writes if a in (0x1BC, 0x284)],
                             [(0x1BC, 1), (0x284, tail)])
            self.assertEqual(writes[47][1] >> 8, 0xA5A5A5)
            self.assertEqual(writes[-1][1] >> 24, 0xA5)

    def test_completion(self):
        for start in self.host.launches[:2]:
            stores = [(i, b["store_index"]) for i, (p, _, b) in enumerate(self.host.rows, 1)
                      if start < i <= start+FINISH and b["store"]]
            self.assertEqual(sorted(j for _, j in stores), list(range(175)))
            self.assertEqual(stores[0][0], start+136)
            self.assertEqual(stores[-1], (start+2161, 174))

    def test_first(self):
        for number, phase, pin, required, injected in FIRST.values():
            self.assertEqual(self.host.rows[number-1][1 if phase == "after" else 2][pin], required)
            self.assertNotEqual(required, injected)

    def test_audit_rejects_damaged_store_and_response(self):
        from .audit import check
        for i, pin, detail in ((520, "store_sum", "bad result"), (2572, "rdata", "stalled")):
            rows = self.host.rows.copy()
            p, a, b = rows[i-1]
            rows[i-1] = (p, a, b | {pin: b[pin] ^ 1})
            with self.assertRaisesRegex(ValueError, detail):
                check(rows, self.host.boundaries)
