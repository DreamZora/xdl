"""Check hold, response and activation scope independently of the hardware run."""

import json
from pathlib import Path
import unittest

from xumi_tools.observe import Difference, points

from .checks import admission, attribution, debt, grants, stable
from .mutations import FAULTS
from .oracle import expected, stimuli

HERE = Path(__file__).parent
RESULTS = HERE.parents[2] / "docs/measurements/stage-98/properties/dynamic.json"


class Admission(unittest.TestCase):
    def setUp(self):
        rows = [json.loads(line) for line in (HERE / "short.jsonl").read_text().splitlines()]
        self.assertEqual(rows, expected(stimuli())[:11])
        self.reference = [(r["inputs"], r["expect"], r.get("before")) for r in rows]
        self.actual = [(i, p.copy(), b and b.copy()) for i, p, b in self.reference]

    def trace(self):
        return points(self.actual, self.reference, reset="rst")

    def test_reset_cancels_despite_new_offer(self):
        report = debt(self.trace(), capacity=1, accepts=admission, compare_occupancy=True)
        self.assertEqual((report["credited"], report["debited"], report["cancelled"]), (4, 3, 1))
        self.assertEqual(stable(self.trace()), dict(stalls=2, delivered=3, cancelled_holds=1))
        self.actual[8][1]["vo"] = 1
        with self.assertRaises(Difference) as err:
            stable(self.trace())
        self.assertEqual(err.exception.rule, "cancel")

    def test_source_changes_are_legal_while_output_stalls(self):
        self.actual[2][1]["dout"] = 4
        with self.assertRaises(Difference) as err:
            stable(self.trace())
        self.assertEqual(err.exception.key, (3, "after", "dout", 1, 4))

    def test_debit_not_last_cycle_delivery(self):
        self.actual[3][2]["dout"] = 3
        with self.assertRaises(Difference) as err:
            attribution(self.trace(), lanes=("a", "b"), capacity=1)
        self.assertEqual(err.exception.key, (4, "before", "dout", 1, 3))

    def test_unknown_grants_are_not_no_grants(self):
        self.actual[1][2]["grant"] = None
        with self.assertRaisesRegex(ValueError, "unknown grant at 2 before"):
            grants(self.trace())

    def test_independent_obligations(self):
        d = json.loads(RESULTS.read_text())
        trials = d["edits"]
        self.assertEqual(set(trials), {"clean", "restored", "inverted", *FAULTS})
        self.assertEqual(trials["clean"], trials["restored"])
        self.assertEqual(trials["inverted"]["updated_contract"], 9)
        for edit in FAULTS:
            t = trials[edit]
            first = "sample {sample} phase={phase} signal={field}".format(**t["transaction"])
            self.assertIn(first, t["native"])
            checks = ("stream", "balance", "grants", "ownership", "deadline")
            self.assertEqual(all("coverage" in t[k] for k in checks), edit == "rotate")
        self.assertEqual(trials["timeout"]["deadline"]["rule"], "drain")
        self.assertEqual(trials["lost"]["deadline"]["sample"], 5)
        self.assertEqual(trials["double"]["grants"]["rule"], "mutex")
        self.assertEqual(trials["orphan"]["grants"]["rule"], "source")
        self.assertEqual(trials["swap"]["ownership"]["rule"], "attribution")
        self.assertEqual(d["stage94"]["fifo0"]["prefixes"]["7"]["status"], "incomplete")
