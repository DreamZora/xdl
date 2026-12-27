import unittest

from ...r6c.shared.__main__ import coverage
from .vectors import BASE, SECOND, IMAGE, control, memory


class TestRegister(unittest.TestCase):
    def test_split_and_restart(self):
        rows, counts = control()
        post = {n: a for n, (_, a, _) in enumerate(rows, 1)}
        self.assertEqual((post[7]["rdata"], post[7]["base"]), (BASE, SECOND))
        self.assertEqual(counts["start"][:2], [9, 22])
        self.assertEqual(counts["ack"][:2], [20, 25])
        self.assertEqual((post[16]["bresp"], post[18]["bresp"]), (2, 2))
        self.assertEqual((post[20]["rdata"], post[22]["rdata"]), (4, SECOND))
        self.assertEqual(post[27]["bresp"], 2)
        self.assertTrue(all(counts["stalls"].values()))
        self.assertEqual(counts["cancelled"], dict(read=1, write=3))
        self.assertEqual(post[len(rows)]["base"], 0)


class TestPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = list(memory())

    def test_competition(self):
        stats = coverage(self.rows)
        self.assertEqual((stats["competition"], stats["grants"], stats["refused"]), (15, 43, 9))
        self.assertTrue(all(stats["stalled"].values()))
        first = [b for _, _, b in self.rows[2:6]]
        self.assertEqual([(b["grant_dma"], b["grant_write"]) for b in first],
                         [(0, 0), (1, 0), (0, 1), (1, 1)])
        self.assertEqual([b["rd_data"] for b in first[:2]], [int.from_bytes(IMAGE[-4:], "little")]*2)
        self.assertEqual(self.rows[10][1]["rd_data"], 0xDE34BE78)

    def test_injection_boundary_and_scan(self):
        replies = [(n, b["d_bresp"]) for n, (p, _, b) in enumerate(self.rows, 1)
                   if not p["rst"] and b["d_bvalid"] and p["d_bready"]]
        self.assertEqual(replies, [(10, 0), (29, 2), (43, 0), (59, 2), (66, 0), (80, 2)])
        scan = [a["probe"] for p, a, _ in self.rows if p["scan"]]
        self.assertEqual(len(scan), 1024)
        self.assertEqual(scan[768:770], [0x87654321, int.from_bytes(IMAGE[3076:3080], "little")])
        # The second injected error preserves 4080. Neither the crossing
        # transfer nor reset changes the preceding burst's other stored data.
        self.assertEqual(scan[-4:], [0x76543210, 0xABCDEF01, 0xABCDEF02, 0x20000004])
