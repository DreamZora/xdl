"""Check the stimuli and expected pin traces without running Xumi."""
import unittest

from . import DST, SRC, vectors


class PairTraces(unittest.TestCase):
    def test_coverage_of_maximum_transfer(self):
        for ids in (1, 2):
            rows = vectors(ids)
            start, = [n for n, (pins, _, _) in enumerate(rows) if pins["length"] == 4096]
            rows = rows[start:]
            for channel, base in (("ar", SRC), ("aw", DST)):
                bursts = [(pre[channel+"addr"], pre[channel+"id"], pre[channel+"len"]+1)
                          for p, _, pre in rows if p[channel+"ready"] and pre[channel+"valid"]]
                self.assertEqual(len(bursts), 258)
                self.assertEqual([slot for _, slot, _ in bursts], [0, ids-1]*129)
                self.assertEqual(bursts[-1], (base+4088, ids-1, 2))
                self.assertTrue(all((a & 4095) + 4*n <= 4096 for a, _, n in bursts))
                self.assertEqual([a+4*i for a, _, n in bursts for i in range(n)],
                                 list(range(base, base+4096, 4)))
            writes = [pre for p, _, pre in rows if p["wready"] and pre["wvalid"]]
            self.assertEqual([w["wdata"] for w in writes], list(range(SRC, SRC+4096, 4)))
            self.assertTrue(all(w["wstrb"] == 15 for w in writes))
            self.assertEqual(sum(w["wlast"] for w in writes), 258)
            self.assertEqual(sum(p["bvalid"] & pre["bready"] for p, _, pre in rows), 258)
            self.assertEqual([n for n, (_, post, _) in enumerate(rows) if post["irq"]],
                             [len(rows)-2])

    def test_wrong_id_does_not_retire_slot_zero(self):
        for ids in (1, 2):
            rows = vectors(ids)
            starts = [i for i, (p, _, _) in enumerate(rows)
                      if p["start"] and p["length"] == 4 and p["dst"] == DST]
            self.assertEqual(len(starts), 2)
            for channel, start in zip(("r", "b"), starts):
                bad = next(i for i in range(start, len(rows)) if rows[i][0][channel+"valid"])
                for i, rid in ((bad, 1), (bad+1, 0)):
                    pins, post, pre = rows[i]
                    self.assertEqual((pins[channel+"valid"], pre[channel+"ready"], pins[channel+"id"]),
                                     (1, 1, rid))
                    self.assertEqual((post["busy"], post["irq"], post["error"]), (rid, 1-rid, 1-rid))
