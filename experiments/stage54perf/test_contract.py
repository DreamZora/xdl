from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .__main__ import PAIRS, ROUNDS, schedule, summarize
from .fixture import EXPR, LIBS, LONG, PACKAGES, ROOTS, SHORT, expected, requests, sources, stimulus


class Contract(unittest.TestCase):
    def test_paired_schedule_and_ratio_direction(self):
        rows = []
        for i in range(ROUNDS):
            planned = list(schedule(i))
            self.assertEqual(set(g for g, _ in planned), set(PAIRS))
            for group, order in planned:
                rows.append(dict(group=group, order=order,
                                 a=dict(cold=1000, replay=1000), b=dict(cold=1300, replay=2000)))
        for group, stats in summarize(rows).items():
            self.assertEqual(sum(r["group"] == group and r["order"] == "ab" for r in rows), ROUNDS//2)
            self.assertTrue(stats["cold"]["inspect"])
            self.assertEqual(stats["cold"]["ratio"], 1.3)
            self.assertGreater(stats["replay"]["a"], stats["replay"]["b"])
            self.assertEqual(stats["replay"]["ratio"], 2)

    def test_identical_sources_and_edit_site(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            leaf = sources(root, True)
            self.assertEqual(leaf, root / PACKAGES[1] / "Multiply.xum")
            for key, path in LIBS.items():
                matches = [root / folder / Path(*key.split(".")).with_suffix(".xum") for folder in ROOTS]
                self.assertEqual([p for p in matches if p.is_file()], [root / path])
            _, exact = requests("exact", leaf)
            _, roots = requests("roots", leaf)
            for key in exact:
                self.assertEqual(exact[key].pop("libraries"), LIBS)
                self.assertEqual(roots[key].pop("library_roots"), ROOTS)
                self.assertEqual(exact[key], roots[key])
            self.assertIn(EXPR+" ^ 1", exact["edit"]["overlays"][str(leaf)])
            self.assertEqual(exact["repeat"], exact["edit"])
            self.assertNotIn("overlays", exact["restore"])

    def test_reset_and_observed_edit(self):
        base = expected(SHORT)
        self.assertEqual([r["after"]["result"] for r in base[:3]], [0, 0, 84*76])
        self.assertEqual(expected(SHORT, True)[1]["after"]["result"], 1)
        rows = list(stimulus(LONG))
        self.assertEqual(sum(row["inputs"]["rst"] for row in rows), 16)
        self.assertNotIn("before", rows[0])
        for prior, current in zip(rows, rows[1:]):
            self.assertEqual(current["before"], prior["expect"])
        self.assertNotEqual(rows[263]["before"]["result"], 0)
        self.assertEqual(rows[263]["expect"]["result"], 0)
