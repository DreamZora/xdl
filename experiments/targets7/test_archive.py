"""Offline replay and invalidation mutants. No synthesis tools needed."""
from copy import deepcopy
import unittest

from . import CASES, HERE, FAST, TYP, fpga
from .archive import check, check_scene, read
from .backend import check_fpga, check_sta
from .run import restore
from .speed import audit


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.e, cls.rows, cls.ecp = read(HERE/"evidence")
        cls.base = cls.e["scenes"]["base"]
        cls.keys = cls.base["keys"]
        cls.reports = cls.e["reports"]

    def test_complete(self):
        summary = check(self.e, self.rows, self.ecp)
        self.assertEqual(summary["timings"]["base"], summary["timings"]["restore"])

    def test_old_library_and_logic(self):
        env = deepcopy(self.e["env"])
        env["libraries"][TYP] = env["libraries"][FAST]
        with self.assertRaisesRegex(ValueError, "stale target"):
            check_scene(CASES[0], self.base, env, self.reports)
        for name in ("logic", "tight", "low"):
            edit = next(c for c in CASES if c.name == name)
            wrong = deepcopy(self.e["scenes"][name])
            wrong["keys"] = self.keys
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "stale target"):
                check_scene(edit, wrong, self.e["env"], self.reports)

    def test_register_paths(self):
        with self.assertRaisesRegex(ValueError, "stale"):
            check_sta(self.reports[self.keys["sta"]], self.base["results"]["asic_map"]["aliases"],
                      10, self.e["scenes"]["fast"]["keys"]["sta"])
        wrong = deepcopy(self.reports[self.keys["route"]])
        wrong["report"]["detailed_net_timings"].pop()
        with self.assertRaisesRegex(ValueError, "physical endpoints"):
            check_fpga(wrong, fpga("hx1k").device.config, 10, True)
        bad = deepcopy(self.reports[self.keys["place"]])
        bad["sdf"] = bad["sdf"].replace("(SETUPHOLD", "(DROP", 1)
        with self.assertRaisesRegex(ValueError, "setup"):
            check_fpga(bad, fpga("hx1k").device.config, 10, False)

    def test_speed_and_tamper(self):
        with self.assertRaisesRegex(ValueError, "speed"):
            audit(self.ecp["reports"]["6"], "8")
        key = self.keys["route"]
        with self.assertRaisesRegex(ValueError, "damaged"):
            restore(dict(key=key, payload=self.reports[key], sha256="0"*64), key)
