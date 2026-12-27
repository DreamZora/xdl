"""Negative controls using real package graphs, no compiler or simulator needed."""
from copy import deepcopy
import unittest

from ..project_manifest.targets import resolve
from . import EXAMPLES, model
from .binding import estimate, render, select


class Selection(unittest.TestCase):
    def setUp(self):
        self.t = resolve(EXAMPLES/"ice40.toml")
        self.p = self.t.primitive.config

    def test_order_and_tie(self):
        original = select(self.t)
        self.p["registers"].reverse()
        self.assertEqual(select(self.t), original)
        self.p["registers"].append(deepcopy(original))
        with self.assertRaisesRegex(ValueError, "E_AMBIGUOUS"):
            select(self.t)

    def test_incompatible_and_missing(self):
        select(self.t)["device"] = "other"
        with self.assertRaisesRegex(ValueError, "E_DEVICE"):
            select(self.t)
        self.p["registers"].clear()
        with self.assertRaisesRegex(ValueError, "E_MISSING"):
            select(self.t)

    def test_pin_name_and_coverage(self):
        reg = select(self.t)
        reg["inputs"]["E"] = ["enable | rst"]
        with self.assertRaisesRegex(ValueError, "E_PIN"):
            render("SampleReg", reg)
        del reg["inputs"]["E"]
        with self.assertRaisesRegex(ValueError, "E_PIN"):
            render("SampleReg", reg)

    def test_no_implicit_model(self):
        reg = select(self.t)
        with self.assertRaisesRegex(ValueError, "E_MODEL"):
            model(self.t, reg)
        with self.assertRaisesRegex(ValueError, "E_STALE_MODEL"):
            model(self.t, reg, EXAMPLES/"packages/LabReg.v")

    def test_semantics(self):
        self.p["width"] = 2
        with self.assertRaisesRegex(ValueError, "E_CONTRACT"):
            select(self.t)

    def test_no_implied_zeros(self):
        ice = estimate(self.t)
        self.assertEqual(len(ice["missing"]), 8)
        self.assertEqual(ice["cell_only_subtotal_ps"], {})
        lab = estimate(resolve(EXAMPLES/"xdl.toml"))
        self.assertEqual(len(lab["missing"]), 5)
        self.assertEqual(lab["cell_only_subtotal_ps"], {"setup_data": 240, "setup_enable": 310})
