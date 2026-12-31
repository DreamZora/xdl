"""Audit the buffered design without requiring Liberty, Yosys or OpenSTA."""
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
import unittest

from experiments.evidence import read_json
from experiments.stage57sta.reference import CORNERS, FAST, SLOW, digest, fingerprint
from extensions.ihp.sg13g2.engine.timing.sg13g2 import LIBRARIES
from xumi_tools.extensions import resolve
from .__main__ import DESIGN, HERE, PKG, STATUS
from .endpoints import expected, verify


# The unbuffered comparison preceded the stage 61 package refresh.
BUFFERED_ARCHIVE = "1daa1f71aa8e83ed58738d73d22330a36198086454151e4393d29c3fd3dc6e3d"


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = json.loads((HERE/"results.json").read_bytes())
        cls.cases = cls.archive["cases"]

    def test_inputs_and_artifacts(self):
        self.assertEqual(self.archive["extension_sha256"], fingerprint(resolve([PKG.resolve()], base=PKG.resolve()).lock()))
        self.assertEqual(self.archive["models"], LIBRARIES)
        files = self.archive["sources"]["files"]
        self.assertCountEqual([f["name"] for f in files], ("BufferedMeter", "EventQueue", "Toggle"))
        for f in files:
            self.assertEqual(digest(Path(f["path"])), f["sha256"])
        faults = json.loads((HERE/"faults.json").read_bytes())
        for key in ("related", "reviewed"):
            self.assertEqual(self.cases[key]["timing"], digest(DESIGN/"budgets.xumt"))
            self.assertEqual(self.cases[key]["relation"], digest(DESIGN/f"{key}.toml"))
            self.assertEqual(self.cases[key]["sdc"], faults[key]["sdc"])
            self.assertEqual(self.archive["artifacts"]["mapped.v"], faults[key]["mapped"])

    def test_exact_physical_pairs_and_aliases(self):
        resources = self.archive["resources"]
        verify(resources)
        for (entry,) in resources["aliases"].values():
            text = Path(entry["file"]).read_text().splitlines()[entry["line"]-1]
            name = entry["signal"].split(".")[-1].split("[")[0].removeprefix("xumi$").removesuffix("$meta")
            self.assertEqual(name, text[entry["column"]-1:entry["end_column"]-1])
        for kind in ("repeated", "same_domain_swap", "wrong_reset"):
            other = deepcopy(resources)
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                if kind == "repeated":
                    other["pairs"][0] = other["pairs"][1]
                elif kind == "same_domain_swap":
                    aliases = other["aliases"]
                    aliases["g80"], aliases["g81"] = aliases["g81"], aliases["g80"]
                else:
                    other["sync_controls"]["g81"] = "rx_rst"
                verify(other)

    def test_delta_from_unbuffered_meter(self):
        prior = read_json(BUFFERED_ARCHIVE, "experiments/stage61/results.json")["resources"]

        def name(pin):
            if "/" not in pin:
                return pin
            row, = prior["aliases"][pin.split("/")[0]]
            return row["signal"].removeprefix("EventMeter.")

        old = {(name(a), name(b)) for a, b in prior["pairs"]}
        new = expected()
        self.assertEqual((len(old & new), len(old - new), len(new - old)), (53, 9, 24))
        self.assertTrue(all("queue.count[" in a+b for a, b in new-old))

    def test_limits_and_faults(self):
        self.assertEqual(self.archive["errors"], {"edited_cells": "E_STALE", "missing": "E_BUDGET",
                                                 "queue_waiver": "E_WAIVER", "wrong_clock": "E_CROSSING"})
        self.assertEqual(self.cases.keys(), STATUS.keys())
        for key, case in self.cases.items():
            self.assertEqual(case["status"], {0: "met", 1: "violated", 3: "unresolved"}[STATUS[key]])
            self.assertEqual(len(case["unresolved"]), 2 if key == "unknown" else 0)
            self.assertCountEqual(case["views"], CORNERS)
            for i, corner in enumerate(CORNERS):
                view = case["views"][corner]
                self.assertEqual(view["observed"] + view["waived"], 154)
                self.assertEqual(view["waived"], 4 if key == "reviewed" else 0)
                limits = {"short": {"max": (27, 41, 62)[i]}, "reset": {"max": 8}, "output": {"min": 2}}
                self.assertEqual(view["violations"], limits.get(key, {}))
                for mode in ("min", "max"):
                    self.assertEqual(Decimal(view["worst"][mode]["slack_ns"]) < 0, mode in view["violations"])
        baseline = self.cases["related"]["views"]
        self.assertEqual(baseline, self.cases["unknown"]["views"])
        self.assertEqual(baseline[SLOW]["worst"]["max"]["slack_ns"], "7.798390")
        self.assertEqual(baseline[FAST]["worst"]["min"]["slack_ns"], "0.137666")
