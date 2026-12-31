import json
import unittest

from ..stage57sta.reference import CORNERS, SLOW, digest
from . import HERE, SOURCE, zero
from .__main__ import constant_warning
from .state import count


class Physical(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE/"results.json").read_bytes())
        cls.rows = list(cls.report["modes"].values())

    def test_provenance(self):
        source, = self.report["sources"]["files"]
        self.assertEqual(source["sha256"], digest(SOURCE))
        self.assertEqual(self.report["budgets"], digest(HERE/"budgets.xumt"))
        self.assertEqual([r["public"] for r in self.rows], ["E_PORT: uncertain", "E_PORT: abandoned", "met"])
        for row in self.rows:
            for key, case in row["scenarios"].items():
                self.assertEqual(case["relation"], digest(HERE/f"{key}.toml"))

    def test_partition(self):
        for mode, row in enumerate(self.rows, 1):
            partition = row["partition"]
            bits = 14 if mode == 1 else 15
            self.assertEqual(len(set(partition["cells"].values())), bits)
            self.assertEqual(row["cost"]["registers"], bits)
            self.assertEqual(sum(row["cells"].values()), row["cost"]["total"])
            self.assertEqual(row["truth"]["rows"], 1 << (bits+7))
            self.assertEqual(set(row["truth"]["faults"]), {"committed", "effects"})
            self.assertEqual("unknown_result[0]" in partition["cells"], mode != 1)
            self.assertEqual(partition["roles"]["committed[0]"], "survives_lost" if mode == 1 else "service")
            self.assertIn("E_STATE", partition["rejections"]["merged_alias"])

    def test_dynamic_paths(self):
        for row, pairs, slack in zip(self.rows, (98, 110, 116), ("18.149794", "17.779217", "17.747955")):
            self.assertEqual(row["pairs"], pairs)
            for key, case in row["scenarios"].items():
                self.assertEqual(set(case["views"]), set(CORNERS))
                self.assertEqual(case["views"][SLOW]["rx_setup"]["slack_ns"], slack)
                for v in case["views"].values():
                    self.assertEqual(v["observed"]+v["waived"], 2*pairs)
                    self.assertEqual(v["waived"], 4 if key == "reviewed" else 0)
                    self.assertEqual(bool(v["diagnostic"]), row["public"] != "met")

    def test_unrelated_warning(self):
        inactive = {"abandoned": "constant_zero", "give_up": "unused_input"}
        log = "BEGIN token\nLIB model\nWarning: There is 1 unconstrained endpoint.\n  abandoned\nClock info\n"
        self.assertEqual(constant_warning(log, inactive)[1], "BEGIN token\nLIB model\nClock info\n")
        for change in ("effect", "abandoned\n  serial", "abandoned\nWarning: missing pin"):
            with self.assertRaisesRegex(ValueError, "unexpected STA"):
                constant_warning(log.replace("abandoned", change), inactive)

    def test_zero_evidence(self):
        graph = dict(nodes=[dict(op="ref", signal="k"), dict(op="const", width=1, value=0)],
                     signals={"k": dict(role="wire", bind=1)})
        self.assertTrue(zero(graph, 0))
        graph["signals"]["k"]["bind"] = 0
        self.assertFalse(zero(graph, 0))
        graph["signals"]["k"] = dict(role="register", bind=1)
        self.assertFalse(zero(graph, 0))

    def test_effect_counter(self):
        for q in range(8):
            for apply in (0, 1):
                for reset in (0, 1):
                    bits = count([(q >> n) & 1 for n in range(3)], apply, reset)
                    self.assertEqual(sum(x << n for n, x in enumerate(bits)), 0 if reset else (q+apply) % 8)
