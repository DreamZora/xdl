import unittest

from ..protocol import check
from ..protocol.task import check as check_tasks
from . import A, B, IDLE, cases, malformed, rows


class TestVectors(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.groups = cases()

    def test_continuity(self):
        trace = rows()
        self.assertEqual(trace, [r for group in self.groups.values() for r in group])
        for name, group in self.groups.items():
            with self.subTest(name=name):
                self.assertEqual(group[0][0]["rst"], 1)
                self.assertEqual(group[0][2], IDLE)
                self.assertEqual(group[-1][1], IDLE)
                self.assertEqual([r[1] for r in group[:-1]], [r[2] for r in group[1:]])
        stats = check_tasks(trace)
        self.assertEqual([stats[k] for k in ("starts", "done", "invalid", "read_errors",
                                             "write_errors", "cancelled")], [137, 75, 21, 4, 2, 35])

    def test_address_and_masks(self):
        def bursts(name, ch):
            return [(pre[ch+"addr"], pre[ch+"len"]+1)
                    for pins, _, pre in self.groups[name] if pre[ch+"valid"] and pins[ch+"ready"]]
        self.assertEqual(bursts("split_dst", "ar"), [(A, 2), (A+8, 4), (A+24, 2)])
        self.assertEqual(bursts("split_src", "aw"), [(B, 1), (B+4, 4), (B+20, 2)])
        self.assertEqual([n for _, n in bursts("split_both", "ar")], [1, 1, 4, 1])
        self.assertEqual(len(bursts("stress", "aw")), 257)
        self.assertEqual(bursts("invalid", "ar"), [(A, 1)])  # only the final recovery copy
        self.assertEqual({pre["wstrb"] for _, _, pre in self.groups["tails"] if pre["wlast"]},
                         {1, 3, 7, 15})

    def test_stalls_and_cancellations(self):
        for group, order in (("basic", "together"), ("split_src", "w_first"),
                             ("split_dst", "aw_first")):
            report = check(self.groups[group])
            self.assertEqual(report["handshake_order"][order], report["handshakes"]["aw"])
        self.assertEqual(check(self.groups["resets"])["cancelled"], {"read": 13, "write": 16})
        waits = [pre for pins, post, pre in self.groups["delayed_b"]
                 if pre["bready"] and not pins["bvalid"] and post["busy"]]
        self.assertEqual(len(waits), 3*41)
        failed = check(self.groups["read_error"])["handshakes"]
        self.assertEqual(failed["ar"]-failed["aw"], 4)

    def test_peer_violations(self):
        for name, trace in malformed().items():
            pin = name if name in ("rid", "bid") else "rlast"
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, f" {pin}:"):
                check(trace)
            self.assertEqual(sum(after["error"] and not pre["error"] for _, after, pre in trace), 1)
            self.assertEqual(sum(after["done"] and not pre["done"] for _, after, pre in trace), 1)
