import unittest

from . import cases, requests


class Models(unittest.TestCase):
    def test_reconstruct(self):
        for case, counts in cases():
            n = case.params["N"]
            for word, (data, status) in requests(case.name, n):
                if case.name == "PatchRange":
                    pixels = [(word >> (i*8)) & 255 for i in range(n)]
                    low, high = divmod(data, 256)
                    self.assertEqual((low, high), (sorted(pixels)[0], sorted(pixels)[-1]))
                    self.assertEqual(status, (high > low) + (high >= low+32))
                else:
                    enabled, pending = divmod(word, 1 << n)
                    selected, rest = divmod(data, 1 << n)
                    self.assertEqual(selected | rest, enabled & pending)
                    self.assertEqual(selected, (enabled & pending) & -(enabled & pending))
                    self.assertEqual(selected & rest, 0)
                    self.assertEqual(status, int(bool(selected))+int(bool(rest)))
            self.assertEqual(counts["requests"], counts["accepted"])
            self.assertEqual(counts["accepted"], counts["delivered"]+counts["cancelled"])
            for name in ("cancelled", "blocked", "bubbles", "replaced"):
                self.assertGreater(counts[name], 0)
            if n > 1:
                self.assertGreater(min(counts["categories"]), 0)

    def test_protocol(self):
        for case, _ in cases():
            items = iter(requests(case.name, case.params["N"]))
            expected, held = None, None
            for pins, after, before in case.vectors:
                self.assertEqual(before["dst_valid"], int(expected is not None))
                self.assertEqual((before["dst_data"], before["dst_status"]), expected or (0, 0))
                if held is not None:
                    self.assertEqual((pins["src_valid"], pins["src_data"]), (1, held))
                self.assertEqual(before["src_ready"], int(expected is None or pins["dst_ready"]))
                held = None
                if pins["rst"]:
                    expected = None
                elif before["src_ready"]:
                    if pins["src_valid"]:
                        word, expected = next(items)
                        self.assertEqual(pins["src_data"], word)
                    else:
                        expected = None
                elif pins["src_valid"]:
                    held = pins["src_data"]
                self.assertEqual((after["dst_data"], after["dst_status"]), expected or (0, 0))
            self.assertIsNone(expected)
            self.assertIsNone(next(items, None))
