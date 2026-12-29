"""The predecessor is the previous launch in real order, not the previous matching case."""
import unittest

from ..stage83legacy import read
from .initial import HERE, explain


class Predecessor(unittest.TestCase):
    def test_include_intervening_launches_but_not_the_previous_window(self):
        data = read(HERE / "mixed.json.gz")
        stats = explain(data)
        for cpu in (10, 12):
            with self.subTest(cpu):
                self.assertEqual(stats[f"{cpu}.previous.start.AR"]["count"], 1)
                self.assertEqual(stats[f"{cpu}.previous.changed.AR"]["count"], 285)
                self.assertEqual(stats[f"{cpu}.previous.same.AR"]["count"], 326)
                self.assertEqual(stats[f"{cpu}.previous.changed.B"]["count"], 286)
                self.assertEqual(stats[f"{cpu}.previous.same.B"]["count"], 20)
        data["timed"]["held"]["source"][0] = "different"
        with self.assertRaisesRegex(ValueError, "different first request"):
            explain(data)
