"""Cross-check the bit queue with independently assembled frame integers."""
from collections import deque
import json
from pathlib import Path
import unittest

from .oracle import WIDTHS, vectors


class Gear(unittest.TestCase):
    def test_frames(self):
        cases = json.loads(Path(__file__).with_name("results.json").read_bytes())["cases"]
        for dims in (*WIDTHS, (8, 8, True)):
            i, o = dims[:2]
            _, _, rows, counts = vectors(*dims)
            name = "serial_loop" if len(dims) == 3 else f"{i}-{o}"
            self.assertEqual(cases[name]["counts"], counts)
            self.assertEqual(cases[name]["samples"] * 2, len(rows))
            frames = deque()
            received = 0
            for ports, pins in rows[::2]:
                if ports["rst"]:
                    frames.clear()
                    sent = sent_size = got = got_size = 0
                    continue
                if ports["ready_out"] and pins["valid_out"] == "1":
                    n = int(pins["count_out"], 2)
                    data = int(pins["data_out"], 2)
                    self.assertLess(data, 1 << n)
                    got |= data << got_size
                    got_size += n
                    if pins["last_out"] == "1":
                        self.assertEqual(frames.popleft(), (got, got_size))
                        got = got_size = 0
                        received += 1
                    else:
                        self.assertEqual(n, o)
                if ports["valid_in"] and pins["ready_in"] == "1":
                    sent |= ports["data_in"] << sent_size
                    sent_size += i
                    if ports["last_in"]:
                        frames.append((sent, sent_size))
                        sent = sent_size = 0
            self.assertEqual(received, counts["tails"])
            self.assertFalse(frames or sent_size or got_size)
