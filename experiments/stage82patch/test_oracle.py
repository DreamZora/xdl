"""No compiler required. Challenge the scoreboard independently of hardware structure."""
import json
from pathlib import Path
import unittest

from .oracle import BASE, EXTRA, FULL, merge, ports, replay, report, vectors


class PatchTask(unittest.TestCase):
    def test_seal_and_detection(self):
        actual = report()
        self.assertEqual(actual, json.loads(Path(__file__).with_name("expected.json").read_bytes()))
        for phase, faults in (("original", BASE), ("modified", BASE + EXTRA)):
            first = actual[phase]["first"]
            self.assertEqual(set(first), set(faults))
            self.assertEqual(first["read_new"], [8, "after", "rsp_data", 2105, 2265])
            self.assertEqual(first["stall_writes"], [10, "before", "wr_ready", 1, 0])
            self.assertTrue(all(good != bad for _, _, _, good, bad in first.values()))
        modified = actual["modified"]["first"]
        self.assertEqual(modified["whole_word"], [9, "after", "rsp_data", 2520, 2344])
        self.assertEqual(modified["same_value"], [29, "after", "rsp_bypass", 1, 0])
        self.assertEqual(modified["zero_mask"], [30, "after", "rsp_bypass", 0, 1])

    def test_original_observations_after_edit(self):
        original = vectors()
        post_off, coverage = replay(True, force_old=True)
        for prior, revised in zip(original, post_off, strict=True):
            query, after, before = revised
            self.assertEqual(query.pop("rd_post"), 0)
            self.assertEqual(after.pop("rsp_bypass"), 0)
            self.assertEqual(before.pop("rsp_bypass"), 0)
            self.assertEqual(prior, revised)
        self.assertEqual(coverage["bypass"], 0)

    def test_cold_start_requires_full_word(self):
        with self.assertRaises(ValueError):
            merge(None, 0, FULL - 1)
        self.assertEqual(merge(None, 0, FULL), 0)
        for mask in range(FULL + 1):
            self.assertEqual(merge(0xCAB, 0x052, mask), (0xCAB & ~mask) | (0x052 & mask))

    def test_transactions(self):
        for modified in (False, True):
            ins, outs = ports(modified)
            del ins["clk"]
            rows = vectors(modified)
            self.assertEqual(len(rows), 701)
            store, queue = {}, []
            accepted = drained = cancelled = 0

            def observe(pins, ready):
                self.assertEqual(pins["wr_ready"], 1)
                self.assertEqual(pins["rd_ready"], int(not queue or ready))
                self.assertEqual(pins["rsp_valid"], len(queue))
                expected = queue[0] if queue else (0, 0, 0, 0)
                got = tuple(pins[k] for k in ("rsp_data", "rsp_tag", "rsp_error"))
                self.assertEqual((*got, pins.get("rsp_bypass", 0)), expected)

            for q, after, before in rows:
                for record, shape in [(q, ins), (before, outs), (after, outs)]:
                    self.assertEqual(record.keys(), shape.keys())
                    for key, val in record.items():
                        self.assertTrue(type(val) is int and 0 <= val < 1 << shape[key])
                if q["rst"]:
                    cancelled += len(queue)
                    queue.clear()
                    self.assertEqual(after, dict.fromkeys(outs, 0))
                    self.assertEqual(before, after)
                    continue
                observe(before, q["rsp_ready"])
                if queue and q["rsp_ready"]:
                    queue.pop()
                    drained += 1
                a, b = q["rd_addr"], q["wr_addr"]
                if q["rd_valid"] and not queue:
                    accepted += 1
                    previous = store[a] if a < 6 else 0
                    selected = (q["wr_valid"] and a == b and a < 6 and
                                q.get("rd_post", 0) and q["wr_mask"])
                    val = previous ^ ((previous ^ q["wr_data"]) & selected)
                    queue.append((val, q["rd_tag"], int(a >= 6), int(bool(selected))))
                if q["wr_valid"] and b < 6:
                    if b not in store:
                        self.assertEqual(q["wr_mask"], FULL)
                    m = q["wr_mask"]
                    store[b] = (store.get(b, 0) & ~m) | (q["wr_data"] & m)
                observe(after, q["rsp_ready"])
            self.assertEqual((accepted, drained, cancelled), (324, 320, 4))
            self.assertFalse(queue)
            self.assertEqual(set(store), set(range(6)))
