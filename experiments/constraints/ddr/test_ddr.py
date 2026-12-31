"""Offline replay of the retained primary-corner reports and coverage counterexamples."""
import json
import unittest

from ...holdout import original
from ...stage7d.measure import digest
from ...stage10 import PROJECT
from .analyze import check, effective, observations, skew
from .execute import HERE
from .ports import BOARD, PORTS, SCENES, endpoints, expected

ARCHIVE = HERE/"evidence"
REPORT = json.loads((ARCHIVE/"report.json").read_text())
PINS = endpoints(REPORT["v"]["mapping"])
LOG = (ARCHIVE/"both.log").read_text()
SUM = [f"sum[{i}]" for i in range(5)]


def tables(path):
    header, *lines = path.read_text().splitlines()
    if header.split()[4:] != list(SCENES):
        raise ValueError("wrong scene order")
    views = {name: {} for name in SCENES}
    for line in lines:
        fields = line.split("\t")
        key = tuple(fields[:4])
        for name, result in zip(SCENES, fields[4:], strict=True):
            if result != "-":
                if key in views[name]:
                    raise ValueError("duplicate path")
                views[name][key] = tuple(map(int, result.split()))
    return views


class Coverage(unittest.TestCase):
    def test_inputs(self):
        self.assertEqual(REPORT["board"], digest(BOARD))
        self.assertEqual(REPORT["probe"], digest(HERE/"probe.tcl"))
        for filename, checksum in REPORT["inputs"]["sha256"].items():
            self.assertEqual(digest(original(PROJECT.parent)/filename), checksum)
        self.assertIn("E_TIMING_CONFLICT", REPORT["timing_ir"])
        for fmt in ("v", "rtlil"):
            view = REPORT[fmt]
            self.assertEqual(view["native"]["status"], "unsupported")
            self.assertIn('invalid command name "set_bus_skew"', view["native"]["log"])
            self.assertEqual(view["mapping"]["sums"], 256)
            self.assertEqual(set(endpoints(view["mapping"])), set(PORTS))

    def test_actual_delay_and_transition(self):
        stamps = REPORT["v"]["artifacts"]["both"]
        for ext in ("sdc", "effective", "log"):
            self.assertEqual(stamps[ext], digest(ARCHIVE/("both." + ext)))
        rows = observations(LOG, PINS)
        self.assertEqual({k: v[0] for k, v in rows.items()}, expected())
        self.assertEqual(effective((ARCHIVE/"both.effective").read_text()), expected())
        kept = effective((ARCHIVE/"overwrite.effective").read_text())
        self.assertEqual(kept, {k: v for k, v in expected().items() if k[1] == "fall"})
        self.assertEqual(rows, tables(ARCHIVE/"v.tsv")["both"])

    def test_complete_matrix(self):
        left, right = (tables(ARCHIVE/(name+".tsv")) for name in ("v", "rtlil"))
        self.assertEqual(left, right)
        self.assertEqual([len(left[k]) for k in SCENES], [104, 52, 102, 103, 104, 104])
        for fmt in ("v", "rtlil"):
            for name, table in left.items():
                summary = REPORT[fmt]["scenarios"][name]
                self.assertEqual(summary["observed"], len(table))
                want = expected()
                if name == "tight":
                    want["sum[4]", "rise", "rise", "min"] = -900
                self.assertEqual(summary["matched"], sum(row[0] == want[k] for k, row in table.items()))
                self.assertEqual(summary["worst_fs"], min(row[1] for row in table.values()))

    def test_missing_skew_member_and_alias(self):
        rows = observations(LOG, PINS)
        self.assertEqual(skew(rows, SUM), REPORT["v"]["external_skew"])
        for group in (SUM[:-1], SUM[:-1]+["lhs[0]"], SUM[:-1]+["sum[1]"]):
            with self.assertRaisesRegex(ValueError, "member"):
                skew(rows, group)
        del rows["sum[1]", "rise", "fall", "max"]
        with self.assertRaisesRegex(ValueError, "incomplete"):
            skew(rows, SUM)

    def test_bad_reports(self):
        for changed in (LOG[:-10], LOG.replace("BIT lhs[0]", "BIT lhs[1]", 1),
                        LOG.replace("^ lhs[0]", "v lhs[0]", 1),
                        LOG.replace("clock clk (fall edge)", "clock clk (rise edge)", 1),
                        LOG.replace("slack (MET)", "slack (VIOLATED)", 1)):
            self.assertNotEqual(changed, LOG)
            with self.assertRaises(ValueError):
                observations(changed, PINS)
        with self.assertRaisesRegex(ValueError, "stale"):
            check(ARCHIVE, "both", {"sdc": REPORT["v"]["artifacts"]["tight"]["sdc"]}, PINS)
