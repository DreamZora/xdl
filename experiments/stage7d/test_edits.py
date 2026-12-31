"""Guard the benchmark against accepting stale builds as fast edits."""
from pathlib import Path
import unittest
from unittest.mock import patch

from .cases import workloads
from .edits import changes, check, compare, inventory, paired, paired_identity


class Edits(unittest.TestCase):
    def test_paired_sessions_balance_both_orders(self):
        def trace(build, rounds, suite="base"):
            for i in range(len(workloads(suite)) * 5 * rounds):
                yield ("c", i % 5, i // 5, ("cold", "warm")[i % 2], build, build+1, 1, 0,
                       "E_NAME" if build == 3 else "sv")
        with patch("experiments.stage7d.edits.measure", trace):
            rows = list(paired(1, 2, 4))
            self.assertEqual(len(list(paired(1, 2, 4, "extended"))), 4 * 5 * 4)
            for edit in range(5):
                orders = {(r[3], r[9]) for r in rows[:20] if r[1] == edit}
                self.assertEqual(len(orders), 4)
            for row in rows:
                self.assertEqual(row[4:6], (2, 3))
                self.assertEqual(row[-2:], (1, 2))
            with self.assertRaisesRegex(ValueError, "rebuild changed"):
                list(paired(1, 3, 1))

    def test_paired_identity_keeps_default_format_and_tracks_each_suite(self):
        with patch("experiments.stage7d.edits.digest", return_value="digest"):
            base = paired_identity(None, None, 404)
            extra = paired_identity(None, None, 404, "extended")
        self.assertEqual(set(base), {"baseline", "candidate", "rounds", "sources"})
        self.assertEqual(extra["suite"], "extended")
        for meta, suite in ((base, "base"), (extra, "extended")):
            self.assertEqual(set(meta["sources"]),
                             {str(p.relative_to(Path.cwd())) for c in workloads(suite) for p in c.sources})

    def test_sequence_and_dependency_scope(self):
        expected = {"counter": (1, 1), "adder65": (1, 1), "fifo2": (1, 1),
                    "pair": (5, 5), "uart": (2, 2), "rig": (11, 7)}
        for case in workloads():
            with self.subTest(case=case.name):
                sources = {p: p.read_text() for p in case.sources}
                steps = changes(case, sources)
                self.assertEqual([s[0] for s in steps],
                                 ["unchanged", "comment", "body", "error", "repair"])
                total, moved = expected[case.name]
                self.assertEqual(len(inventory(case)), total)
                self.assertEqual(len(steps[1][3]), moved)
                self.assertEqual(steps[2][3], {case.top})
                self.assertEqual(steps[2][2], steps[4][2])
                self.assertEqual(steps[4][3], set())

    def test_extended_leaf_edits_and_first_error(self):
        # Expected sets count specializations once even for two queue or MAC instances.
        fifo = "Fifo2$W$8"
        expected = {
            "pipe": ({"Pipe", fifo}, set(), "Fifo2", 2, "!a.ready_in"),
            "round_robin": ({"RoundRobinTx", "UartTx$DIV$3", fifo}, {"Grant"},
                            "Fifo2", 2, "!grant.source_b"),
            "alu32": ({"Alu32"}, set(), "Alu32", 3, "!arith"),
            "mac2": ({"Mac2", "Mac1", "Mul8"}, set(), "Mul8", 3, "!load0"),
        }
        for case in workloads("extended"):
            with self.subTest(case=case.name):
                rebuilt, reused, leaf, line, inverted = expected[case.name]
                self.assertEqual(inventory(case), rebuilt | reused)
                sources = {p: p.read_text() for p in case.sources}
                original, moved, body, broken, repair = changes(case, sources)
                self.assertEqual(original, ("unchanged", case.sources[0], sources[case.sources[0]], set()))
                self.assertEqual(moved[3], rebuilt)
                self.assertTrue(moved[2].splitlines()[line-1].startswith("module " + leaf))
                self.assertEqual(body[3], {case.top})
                self.assertIn(inverted, body[2])
                self.assertEqual(broken, ("error", case.sources[0],
                                          body[2].replace(inverted, "!missing_pin"), None))
                self.assertEqual(repair, ("repair", case.sources[0], body[2], set()))
                marker = f"xumi:{moved[1]}:{line}:8"
                self.assertEqual(compare("comment", moved[1], "old", [marker], [marker],
                                         moved[2]), marker)
                stale = f"xumi:{moved[1]}:{line-1}:8"
                with self.assertRaisesRegex(ValueError, "stale source"):
                    compare("comment", moved[1], "old", [stale], [stale], moved[2])

    def test_failed_edit_requires_exact_source_and_no_artifact(self):
        text = "module\n  !missing_pin"
        row = dict(ok=False, error="f.xum:2:4: E_NAME: unknown missing_pin")
        check(row, None, None, "f.xum", text)
        for bad in (dict(sv="old"), dict(ok=True), dict(error="E_NAME: missing_pin"),
                    dict(error=row["error"].replace(":4:", ":3:"))):
            with self.assertRaises(ValueError):
                check(row | bad, None, None, "f.xum", text)

    def test_healed_session_must_reuse_prior_success(self):
        case = next(c for c in workloads() if c.name == "uart")
        row = dict(ok=True, top=case.top, sv="rtl", rebuilt=[], reused=list(inventory(case)))
        check(row, case, set())
        for bad in (dict(rebuilt=[case.top]), dict(reused=[case.top] * 2), dict(sv="")):
            with self.assertRaises(ValueError):
                check(row | bad, case, set())

    def test_divergence_duplicates_and_wrong_line(self):
        self.assertEqual(compare("error", "f", "old", [None, "E"], [None, "E"]), "old")
        for label, cold, warm in (("repair", "new", "new"), ("body", "old", "old"),
                                  ("body", "new", "stale"), ("comment", "line1", "line1")):
            with self.assertRaises(ValueError):
                compare(label, "f", "old", [cold], [warm])
