"""Offline consistency checks. Run the package itself for a fresh compiler comparison."""
import hashlib
import json
import unittest

from . import expected
from .frozen import FIXTURE, MUTATIONS, REG, REJECTIONS, STAGE
from .__main__ import OUTPUT, digest, identities


class Composition(unittest.TestCase):
    def setUp(self):
        self.report = json.loads(OUTPUT.read_text())

    def test_inputs(self):
        self.assertEqual(self.report["compilers"], identities({}))
        self.assertEqual(self.report["sources"], {
            str(p.relative_to(FIXTURE)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in FIXTURE.rglob("*.xdl")
        })
        self.assertEqual(len(self.report["sources"]), 5)

    def test_trajectory(self):
        positive = self.report["positive"]
        self.assertEqual(set(positive), {"base", "reverse", "single", "wide",
                                         "interface_name", "same_width_error"})
        self.assertEqual(positive["base"], positive["reverse"])
        for case, row in positive.items():
            n, w = {"single": (1, 1), "wide": (4, 33)}.get(case, (3, 3))
            self.assertEqual((row["n"], row["w"]), (n, w))
            self.assertEqual((row["definitions"], row["paths"]), (5, 2 * n + 3))
            self.assertEqual(row["samples"], 15)
            self.assertEqual(row["trace"], digest(list(expected(n, w, case == "same_width_error"))))
        wrong = positive["same_width_error"]["first_mismatch"]
        self.assertEqual(wrong["sample"], 3)
        self.assertEqual(wrong["expected"]["mirror_data"], 13)
        self.assertEqual(wrong["actual"]["mirror_data"], 10)
        wide = list(expected(4, 33))
        self.assertEqual(wide[6]["after"]["mirror_data"], (1 << 34) - 1)
        self.assertEqual(wide[8]["after"]["mirror_data"], 0)

    def test_locations(self):
        errors = self.report["rejected"]
        self.assertEqual(set(errors), set(REJECTIONS))
        self.assertEqual(self.report["restored"], 17)
        for case, (code, file, line, token) in REJECTIONS.items():
            row = errors[case]
            self.assertEqual((row["code"], row["token"]), (code, token))
            src = (FIXTURE / file).read_text()
            if case in MUTATIONS:
                target, old, new = MUTATIONS[case]
                self.assertIn(old, (FIXTURE / target).read_text())
                if target == file:
                    src = src.replace(old, new)
            loc, col = row["primary"].rsplit(":", 1)
            self.assertEqual(loc, f"{file}:{line}")
            self.assertTrue(src.splitlines()[line - 1][int(col) - 1:].startswith(token))
        layout = errors["different_layout"]
        self.assertEqual(layout["primary"], f"{STAGE}:7:15")
        self.assertEqual(layout["secondary"], f"{REG}:1:68")
        self.assertIn("Word field 1 (data vs valid)", layout["message"])
        self.assertIn("Top.back$gen$0", errors["self_loop"]["message"])
