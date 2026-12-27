import unittest

from .oracle import logged, scale, strip


class Reference(unittest.TestCase):
    def test_first_frame(self):
        frame = [r["after"] for r in strip(4, True)][:11]
        self.assertEqual([r["cursor"] for r in frame], [0, 5, 10, 15, 4, 9, 14, 3, 8, 13, 2])
        self.assertEqual([r["nearest"] for r in frame],
                         [0, 479, 510, 0, 31, 416, 510, 2, 95, 126, 128])
        self.assertEqual(frame[1]["numerator"], 1917)
        self.assertEqual(frame[10]["code"], 127)
        self.assertEqual(frame[10]["last"], 1)

    def test_coverage(self):
        samples = list(strip(5, False))
        pairs = {(r["before"]["position"], r["inputs"]["sample"]) for r in samples if r["after"]["sent"]}
        self.assertEqual(len(pairs), 2560)
        values = [scale(*pair) for pair in pairs]
        self.assertEqual([(min(c), max(c)) for c in zip(*values)], [(-510, 510), (-128, 128), (-128, 127)])
        self.assertTrue(any(r["after"]["slot"] == 31 for r in samples))

    def test_log(self):
        rows = list(logged(True))
        self.assertEqual(rows[2]["after"]["history"], dict(known=0, value=0))
        self.assertEqual(rows[3]["after"]["history"], dict(known=15, value=15))
        self.assertTrue(any(r["inputs"]["rst"] and r["before"] and r["before"]["history"]["known"] < 255
                            for r in rows))
