"""Exercise false acceptance, error masking and attribution of historical runs."""
from copy import deepcopy
from itertools import combinations
import json
import unittest

from ..stage88equiv import FORMATS
from .matrix import altered, first_error, scenarios
from .review import RESULT, read, review, verify_matrix


class Checks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = read(RESULT)

    def test_archive(self):
        review(self.data)

    def test_all_columns_and_pairs(self):
        files = self.data["matrix"]["X"]["files"]
        source = json.loads(files["netmap"])
        before = deepcopy(source)
        edits = dict(altered(source))
        self.assertEqual(source, before)
        self.assertEqual(len(edits), 63)
        self.assertEqual(len(set(edits.values())), 63)
        self.assertEqual(sum(k.startswith("swap/") for k in edits), 9)
        self.assertTrue(all(json.loads(raw) != source for raw in edits.values()))

    def test_file_priority(self):
        files = self.data["matrix"]["X"]["files"]
        edits = [s for s in scenarios("X", files) if s[0].startswith("files/")]
        self.assertEqual(len(edits), 30)
        for n in range(1, 5):
            for subset in combinations(FORMATS, n):
                pair = [e for e in edits if tuple(e[2]) == subset]
                self.assertEqual(len(pair), 2)
                self.assertEqual(pair[0][3], pair[1][3][::-1])
                self.assertEqual({e[4] for e in pair}, {first_error(subset[0], files[subset[0]])})

    def test_bad_records(self):
        for key, field, value in (
            ("hardware", "new_replays", 24),
            ("boundary", "rtlil.rs", ""),
            ("mapping", "r8", {}),
            ("programs", "B", self.data["programs"]["A"]),
            ("edges", "A", None),
            ("exports", "r6c", {})):
            with self.subTest(key=key):
                data = deepcopy(self.data)
                data[key][field] = value
                with self.assertRaises(ValueError):
                    review(data)

    def test_false_acceptance_and_incomplete_recovery(self):
        for case, key in (("X", "gates/cells/$xdl$c0/source/column/damaged"),
                          ("Top", "relocate/rtlil/wires/valid"),
                          ("X", "files/gates+v/reverse")):
            with self.subTest(case=case, key=key):
                for phase, replacement in ((1, 0), (2, 1)):
                    matrix = deepcopy(self.data["matrix"])
                    answers = matrix[case]["rows"][key]["replies"]
                    answers[phase] = answers[replacement]
                    with self.assertRaises(ValueError):
                        verify_matrix(matrix)
