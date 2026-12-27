"""Check logical path alignment, slack arithmetic and failure controls offline."""
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xdl_tools.project import digest
from ..stage30c import pairs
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
