"""Byte and frame accounting independent of the implementation and compiler."""
import unittest

from .rle import DRAIN_BOUND, audit_epoch, check, output, records, suite


class RleTransactions(unittest.TestCase):
    def test_exact_limit_and_one_past(self):
        for count, sizes in [(1, [1]), (254, [254]), (255, [255]), (256, [255, 1]),
                             (510, [255, 255]), (511, [255, 255, 1])]:
            self.assertEqual(records(bytes([73])*count),
                             [(73, n, int(i == len(sizes)-1)) for i, n in enumerate(sizes)])
        self.assertEqual(records(b"aaa" + b"b"*256),
                         [(97, 3, 0), (98, 255, 0), (98, 1, 1)])
        self.assertEqual(records(b"a"*256, complete=False), [(97, 255, 0)])
        with self.assertRaises(ValueError):
            records(b"")

    def test_discarded_suffix_and_delivered_prefix(self):
        accepted = [(1, 1, 0), (2, 1, 0), (3, 2, 0), (4, 3, 0)]
        sent = [(4, (1, 2, 0))]
        self.assertEqual(audit_epoch(accepted, sent, True),
                         dict(frames_in=0, frames_out=0, prefix_bytes=2, discarded=2))
        for invalid in [[(3, (1, 2, 0))], [(4, (1, 2, 1))], sent * 2]:
            with self.assertRaises(ValueError):
                audit_epoch(accepted, invalid, True)
        with self.assertRaises(ValueError):
            audit_epoch(accepted, sent, False)

    def test_missing_duplicate_wrap_and_cross_frame(self):
        accepted = [(1, 99, 1), (2, 99, 1)]
        correct = [(3, (99, 1, 1)), (4, (99, 1, 1))]
        self.assertEqual(audit_epoch(accepted, correct, False)["frames_out"], 2)
        for invalid in [correct[:1], correct + [(5, (99, 1, 1))],
                        [(3, (99, 0, 1)), correct[1]], [(3, (99, 2, 1))]]:
            with self.assertRaises(ValueError):
                audit_epoch(accepted, invalid, False)

    def test_trace(self):
        rows, stats = suite()
        self.assertEqual((len(rows), stats["active_cycles"]), (2825, 2822))
        self.assertEqual((stats["bytes_in"], stats["runs_out"]), (2557, 195))
        self.assertEqual((stats["frames_in"], stats["frames_out"]), (33, 32))
        self.assertEqual((stats["peak_runs"], stats["peak_bytes"]), (2, 510))
        self.assertEqual(stats["max_drain"], DRAIN_BOUND)
        self.assertEqual([(i["discarded"], i["prefix_bytes"]) for i in stats["interruptions"]],
                         [(1, 0), (2, 2)])
        self.assertTrue(all(stats[k] > 0 for k in ("input_stalls", "output_stalls", "simultaneous")))
        runs = [output(before) for pins, _, before in rows
                if before["valid_out"] and pins["ready_out"] and not pins["rst"]]
        self.assertEqual(runs[:2], [(128, 1, 1)]*2)
        self.assertEqual(runs[20:26], [(42, 254, 1), (42, 255, 1),
                                       (42, 255, 0), (42, 1, 1), (42, 255, 0), (42, 255, 1)])
        self.assertEqual(runs[-2:], [(31, 2, 0), (33, 1, 1)])

    def test_blocked_streams_and_drain(self):
        for i, part, pin, reason in ((2, 1, "last_out", "stalled output"),
                                     (4, 0, "data_in", "producer changed")):
            rows, _ = suite()
            rows[i][part][pin] ^= 1
            with self.assertRaisesRegex(ValueError, reason):
                check(rows)
        rows, _ = suite()
        with self.assertRaises(ValueError):
            check(rows[:-2])
