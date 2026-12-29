import json
import unittest

from . import HERE
from .boundaries import handshakes, masks


class Boundaries(unittest.TestCase):
    def test_unknown_indices_against_all_completions(self):
        saved = json.loads((HERE / "boundaries.json").read_bytes())
        for name, count, loss in (("XMux", 16, 388), ("XOneHotDecode", 64, 16296)):
            self.assertEqual(saved[name].keys(), {str(n) for n in range(1, count + 1)})
            for key, row in saved[name].items():
                n = int(key)
                width = max(1, (n - 1).bit_length())
                self.assertEqual(row["events"], 3 ** width)
                candidates = set()
                for event in masks(width):
                    pins = event["inputs"]
                    lo, mask = pins["payload"], pins["mask"]
                    candidates.add((lo, mask))
                    self.assertEqual(lo & mask, 0)
                    possible = {address < n for address in range(1 << width)
                                if address & ~mask == lo}
                    self.assertEqual(possible, {lo < n, (lo | mask) < n})
                self.assertEqual(len(candidates), 3 ** width)
            self.assertEqual(sum(r["lost"] for r in saved[name].values()), loss)

    def test_full_release_and_replacement(self):
        for capacity in (1, 2):
            rows = handshakes(capacity, 8)
            self.assertEqual(len(rows), 1536)
            stalled, replacement, cancelled = False, False, False
            for row in rows[1:]:
                pins, before, after = row["inputs"], row["before"], row["expect"]
                if pins["rst"]:
                    cancelled |= before["valid_out"] == 1
                    self.assertEqual(after, dict(ready_in=1, valid_out=0, data_out=0))
                elif pins["ready_out"] and pins["valid_in"]:
                    stalled |= before["ready_in"] == 0
                    replacement |= before["ready_in"] == before["valid_out"] == after["valid_out"] == 1
            self.assertEqual(stalled, capacity == 2)
            self.assertTrue(replacement and cancelled)
