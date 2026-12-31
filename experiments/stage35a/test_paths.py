"""Check logical path alignment, slack arithmetic and failure controls offline."""
from decimal import Decimal
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.project import digest
from xumi_tools.timing import LIBRARIES
from ..stage30c import FORMATS, WIDTHS, pairs
from ..stage30c.measure import load
from . import HERE
from .paths import HEADER, MODES, distribution, read_table


class Paths(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"test.tsv"
        self.rows = [f"{a}\t{b}\t{mode}\t1\t1\t0.000000" for a, b in pairs(2) for mode in MODES]

    def write(self, rows):
        self.path.write_text("\n".join(["\t".join(HEADER), *rows])+"\n")
        worst = dict(start="entry[0]", end="picked[1]", slack_ns="0.000000",
                     arrival_fs=1, required_fs=1, violations=0)
        return dict(table_sha256=digest(self.path), observed=len(self.rows), min=worst, max=worst)

    def test_by_name_not_position_and_zero_slack(self):
        base = read_table(self.path, 2, self.write(self.rows))
        size = read_table(self.path, 2, self.write(self.rows[::-1]))
        key = ("entry[1]", "picked[1]", "max")
        size[key] = 2, 1, Decimal("-0.000001")
        setup = distribution(base, size, "max")
        self.assertEqual((setup["regressed"], setup["unchanged"], setup["fixed"]), (1, 6, 0))
        self.assertEqual(setup["introduced"], [setup["largest_loss"]])
        self.assertEqual(setup["largest_loss"]["end"], key[1])
        self.assertEqual(distribution(size, base, "max")["fixed"], 1)
        hold = distribution(base, size, "min")
        self.assertEqual(hold["unchanged"], 7)
        self.assertIsNone(hold["largest_loss"])
        size["req[0]", "entry[0]", "min"] = 2, 1, Decimal("0.000001")
        with self.assertRaisesRegex(ValueError, "E_IO"):
            distribution(base, size, "min")

    def test_bad_table(self):
        view = self.write(self.rows)
        self.write(self.rows[::-1])
        with self.assertRaisesRegex(ValueError, "E_DIGEST"):
            read_table(self.path, 2, view)
        for rows in (self.rows[:-1], self.rows[:-1]+self.rows[:1]):
            with self.assertRaisesRegex(ValueError, "E_COVERAGE"):
                read_table(self.path, 2, self.write(rows))
        wrong = [self.rows[0].replace("0.000000", "-0.000002"), *self.rows[1:]]
        with self.assertRaisesRegex(ValueError, "E_SLACK"):
            read_table(self.path, 2, self.write(wrong))
        view = self.write(self.rows)
        view["min"]["violations"] = 1
        with self.assertRaisesRegex(ValueError, "E_SUMMARY"):
            read_table(self.path, 2, view)


class Archive(unittest.TestCase):
    def test_profiles_and_transitions(self):
        rows = load(HERE/"paths.json")
        samples = load(HERE/"report.json")["rows"]
        self.assertEqual([(r["width"], r["fmt"], r["corner"]) for r in rows],
                         list(product(WIDTHS, FORMATS, LIBRARIES)))
        new = []
        for row in rows:
            w, fmt, corner = row["width"], row["fmt"], row["corner"]
            views = {r["profile"]: r["views"][corner] for r in samples
                     if r["name"] == "tree" and (r["width"], r["fmt"]) == (w, fmt)}
            self.assertEqual(row["table_sha256"], {k: views[k]["table_sha256"] for k in ("base", "size")})
            self.assertEqual(row["io_pairs_unchanged"], 2*w+2)
            for mode in MODES:
                changes = row[mode]
                improved, regressed, unchanged = (changes[k] for k in ("improved", "regressed", "unchanged"))
                self.assertEqual(improved + regressed + unchanged, w*(w+1)//2 + 2*w)
                self.assertLessEqual(changes["fixed"], improved)
                self.assertLessEqual(len(changes["introduced"]), regressed)
                self.assertEqual(views["base"][mode]["violations"] - changes["fixed"]
                                 + len(changes["introduced"]), views["size"][mode]["violations"])
                for point in [changes["largest_loss"], *changes["introduced"]]:
                    self.assertIn((point["start"], point["end"]), pairs(w))
                    delta = Decimal(point["size_ns"]) - Decimal(point["base_ns"])
                    self.assertLess(delta, 0)
                    self.assertEqual(delta, Decimal(point["delta_ns"]))
                for point in changes["introduced"]:
                    new.append((w, fmt, corner, mode, point["start"], point["end"],
                                point["base_ns"], point["size_ns"]))
        self.assertEqual(new, [(65, "gates", "slow_1p08V_125C", "max", "entry[36]", "picked[42]",
                                "0.022853", "-0.005901")])
