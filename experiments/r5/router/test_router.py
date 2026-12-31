"""Validate address overlap, split writes and explicit error phases without Xumi."""
from collections import Counter
from hashlib import sha256
from types import SimpleNamespace
import unittest

from ...stage6a.oracle import vectors_text
from . import IO, RAM, ROM, VECTORS, first, rows, schedule


class ScriptTests(unittest.TestCase):
    def test_each_observable_channel(self):
        for fast, count in [(False, 500), (True, 442)]:
            vectors = list(rows(fast))
            self.assertEqual(len(vectors), count)
            events = Counter()
            masks = set()
            for pins, after, before in vectors:
                if pins["rst"]:
                    self.assertEqual(after, dict.fromkeys(after, 0) | {"hready": 1})
                    continue
                if before["hready"] and pins["htrans"]:
                    events["accepted"] += 1
                if before["hresp"]:
                    events["last" if before["hready"] else "first"] += 1
                for port in ("s0_", "s1_", "s2_"):
                    for channel in ("ar", "aw", "w"):
                        prefix = port+channel
                        if before[prefix+"valid"] and pins[prefix+"ready"]:
                            events[prefix] += 1
                            if channel == "w":
                                masks.add(before[prefix+"strb"])
            self.assertEqual(masks, {1, 2, 4, 8, 3, 12, 15})
            # One reset cancels the second error beat, another a pending RAM W.
            self.assertEqual(events, dict(accepted=138, first=78, last=77,
                                          s0_ar=6, s0_aw=2, s0_w=2,
                                          s1_ar=11, s1_aw=16, s1_w=15,
                                          s2_ar=12, s2_aw=17, s2_w=17))

    def test_overlapping_success_and_wait(self):
        for fast in (False, True):
            vectors = list(rows(fast))
            for pins, _, before in vectors[2:5]:
                self.assertEqual(pins["haddr"], ROM+1020)
                self.assertEqual(before["s1_wdata"], 0x44332211)
                self.assertEqual(before["s1_wstrb"], 8)
                self.assertEqual(before["hready"], 0)
                self.assertEqual(before["s0_arvalid"], 0)
            self.assertEqual(vectors[2][2]["s1_awaddr"], RAM)
            self.assertEqual(vectors[2][1]["s1_awvalid"], 0)
            self.assertEqual(vectors[6][2]["hready"], int(fast))
            pins, after, before = vectors[6 if fast else 7]
            self.assertEqual((before["hready"], pins["htrans"]), (1, 2))
            self.assertEqual((after["s0_arvalid"], after["s0_arprot"]), (1, 4))

    def test_invalid_never_reaches_leaf(self):
        for fast in (False, True):
            frames = list(schedule(fast))
            data = list(rows(fast))
            rejects = [i for i, slot in enumerate(frames) if slot.phase == "error"]
            self.assertEqual(len(rejects), 74)
            self.assertIn(IO+120, {frames[i].owner.addr for i in rejects})
            invalid = [frames[i].owner for i in rejects]
            for limit in (RAM, RAM+1024, IO+4096):
                self.assertTrue(any(tx.addr < limit < tx.addr+(1 << tx.size) for tx in invalid))
            for index in rejects:
                for i, ready in [(index, 0), (index+1, 1)]:
                    before = data[i][2]
                    self.assertEqual(before, dict.fromkeys(before, 0) | dict(hready=ready, hresp=1))

    def test_expected_first_difference(self):
        for fast in (False, True):
            vectors = list(rows(fast))
            text = vectors_text(SimpleNamespace(vectors=vectors))
            self.assertEqual(sha256(text.encode()).hexdigest(), VECTORS[fast])
            for n, phase, pin, required, injected in first(fast).values():
                self.assertEqual(vectors[n-1][2 if phase == "before" else 1][pin], required)
                self.assertNotEqual(required, injected)

    def test_address_balance(self):
        for fast in (False, True):
            pending = accepted = completed = cancelled = overlaps = 0
            for pins, _, before in rows(fast):
                if pins["rst"]:
                    cancelled += pending
                    pending = 0
                elif before["hready"]:
                    completed += pending
                    offer = int(pins["htrans"] != 0)
                    overlaps += pending * offer
                    pending = offer
                    accepted += offer
            self.assertEqual((accepted, completed, cancelled, pending), (138, 135, 3, 0))
            self.assertEqual(overlaps, 36)
