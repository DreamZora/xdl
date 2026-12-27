from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
import unittest

from ...stage6a.oracle import vectors_text
from . import oracle


class PrefixTests(unittest.TestCase):
    def test_independent_counts(self):
        rows = list(oracle.frames())
        vectors = vectors_text(SimpleNamespace(vectors=rows))
        self.assertEqual(sha256(vectors.encode()).hexdigest(),
                         "47682969e218309b8d65238712f021225ff49e6830f1f53e7e51812a999602b9")
        self.assertEqual(len(rows), 685)
        self.assertEqual(oracle.audit(rows), dict(accepted_words=294, accepted_bytes=428,
                         released_bytes=427, delivered_words=292, batches=101, peak_words=2,
                         cancelled_words=2, unreleased_cancelled_bytes=1, discarded_half=1,
                         triple=143))

    def test_first_difference_is_anchored(self):
        rows = list(oracle.frames())
        for _, _, _, (n, phase, pin, expected, actual) in oracle.FAULTS.values():
            self.assertEqual(rows[n - 1][2 if phase == "before" else 1][pin], expected)
            self.assertNotEqual(expected, actual)

    def test_corrupt_accepted_prefix(self):
        for n, i, key, detail in [(4, 2, "part_tag", "fragment"), (7, 2, "word_out", "output"),
                                  (7, 1, "done", "completion"), (17, 1, "half", "reset")]:
            rows = deepcopy(list(oracle.frames()))
            rows[n - 1][i][key] ^= 1
            with self.assertRaisesRegex(ValueError, f"{detail}.* {n}"):
                oracle.audit(rows)
