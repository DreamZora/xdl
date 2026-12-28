from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
import unittest

from ..stage57sta.reference import CORNERS, digest
from .paths import TOP, fence, verify
from .timing import CASES, HERE, PROJECT


class Timing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = json.loads((HERE/"timing.json").read_bytes())
        cls.pairs, cls.cells, cls.links = verify(cls.result["resources"])

    def test_sources_and_cost(self):
        data = self.result
        self.assertEqual(data["baseline"], digest(HERE.parent/"stage64sta/results.json"))
        for row in data["sources"]["files"]:
            self.assertEqual(row["sha256"], digest(Path(row["path"])))
        for kind in ("related", "reviewed"):
            self.assertEqual(data["cases"][kind]["timing"], digest(PROJECT/"budgets.xdlt"))
            self.assertEqual(data["cases"][kind]["relation"], digest(PROJECT/(kind+".toml")))
        for name, regs, gates in (("BufferedMeter", 14, 41), (TOP, 28, 73)):
            cost = data["cost"][name]
            self.assertEqual((cost["registers"], cost["gates"], cost["total"]), (regs, gates, regs+gates))
            self.assertGreater(Decimal(cost["liberty_area"]), 0)

    def test_reject_swapped_controls_or_missing_dependency(self):
        tx, rx = (self.cells[fence(s)[1]] for s in ("tx", "rx"))
        for key in ("registers", "sync_controls", "aliases"):
            data = deepcopy(self.result["resources"])
            data[key][tx], data[key][rx] = data[key][rx], data[key][tx]
            with self.assertRaisesRegex(ValueError, "wrong controls"):
                verify(data)
        data = deepcopy(self.result["resources"])
        data["pairs"][0] = data["pairs"][1]
        with self.assertRaisesRegex(ValueError, "repeated"):
            verify(data)

    def test_negative_slack(self):
        for case in CASES:
            rec = self.result["cases"][case]
            self.assertEqual(rec["status"], "violated" if case == "late" else "met")
            for corner in CORNERS:
                point = rec["views"][corner]
                self.assertEqual(point["observed"]+point["waived"], 402)
                self.assertEqual(point["waived"], 12 if case == "reviewed" else 0)
                expected = sorted(b for a, b in self.pairs if a == "tx_restart") if case == "late" else []
                self.assertEqual(point["failed_max"], expected)
                self.assertGreater(Decimal(point["worst"]["min"]["slack_ns"]), 0)
                self.assertEqual(Decimal(point["worst"]["max"]["slack_ns"]) < 0, case == "late")

    def test_moved_cut(self):
        request, retry, *_ = [self.cells[s] for s in fence("tx")]
        meta, second = [self.cells[s] for s in fence("rx")[3:5]]
        for corner in CORNERS:
            a, b = (self.result["cuts"][k][corner] for k in ("related", "reviewed"))
            self.assertEqual((a["before"], a["after"], a["error"]), (402, 400, "E_COVERAGE"))
            self.assertEqual((b["before"], b["after"], b["error"]), (390, 390, "E_COVERAGE"))
            self.assertEqual(a["lost"], [f"tx_restart {retry}/D {m}" for m in ("max", "min")])
            self.assertEqual(b["lost"], [f"{meta}/Q {second}/D {m}" for m in ("max", "min")])
            self.assertEqual(b["restored"], [f"{request}/Q {meta}/D {m}" for m in ("max", "min")])
