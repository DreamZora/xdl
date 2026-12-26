"""A faster last run, a tie or mismatched repeats cannot select an engine."""

import unittest

from .summary_4 import FILES, check_extension, compare, decide, intervals, verify_meta


class EngineDecisions(unittest.TestCase):
    def test_exact_strict_gain_and_tail_boundaries(self):
        # Median baseline 100, median absolute deviation 1, so 3% is a tie.
        old = [9900, 9900, 10100, 10100]
        self.assertFalse(compare(old, [9603, 9603, 9797, 9797])["passes"])
        self.assertTrue(compare(old, [9602, 9602, 9796, 9796])["passes"])
        self.assertTrue(compare([100]*101, [105]*101)["p95_ok"])
        self.assertFalse(compare([100]*101, [100]*95 + [106]*6)["p95_ok"])
        with self.assertRaises(ValueError):
            compare([100]*8, [70]*7)

    def test_require_the_same_adjacent_pair_and_both_builds(self):
        sizes = (2, 8, 10, 20)
        self.assertEqual(intervals(sizes, {n: n != 10 for n in sizes}), [(2, 8)])
        ok = {"passes": True, "p95_ok": True}
        slow = {"passes": False, "p95_ok": True}
        first = {n: {"interpreter": ok, "static": ok if n != 2 else slow} for n in sizes}
        second = {n: {"interpreter": ok if n > 8 else slow, "static": ok} for n in sizes}

        def choose(tail=True, default=True):
            return decide(sizes, [first, second], [{"interpreter": {"p95_ok": tail}}], default)

        self.assertEqual(choose()["adjacent"], [(10, 20)])
        self.assertEqual(choose()["reason"], "candidate_for_measured_scope")
        self.assertEqual(choose(False)["reason"], "orc_short_regression")
        self.assertEqual(choose(True, False)["reason"], "default_short_regression")
        first[20]["static"] = slow
        self.assertEqual(choose()["reason"], "no_repeatable_adjacent_gain")

    def test_reject_duplicate_repeat_changed_tools_and_short_only_sweep(self):
        meta = {k: dict(cpus=[1], kernel="linux", python="3", processor="cpu",
                        time="time", time_sha256="timer", version="v", sources={"s": "a"},
                        compiler="jit", standalone="plain", csv_sha256=k, rounds=8, short=102,
                        probe="reuse", llvm="21", repeats=4) for k in FILES}
        meta["short"].update(baseline="old", candidate="plain", versions=["v", "v"])
        meta["packed-short"]["short_only"] = True
        for engine in ("orc", "interpreter"):
            meta[f"session-{engine}"].update(engine=engine, rounds=40)
        errors = dict(compiler="jit", standalone="plain")
        verify_meta(meta, errors, "old")
        ext = [meta["packed"] | dict(extended=True, csv_sha256=n) for n in ("extra", "repeat")]
        check_extension(ext, meta["packed"], "packed")
        for mutation in (dict(probe="wrong"), dict(extended=False), dict(csv_sha256="extra")):
            with self.assertRaises(ValueError):
                check_extension([ext[0], ext[1] | mutation], meta["packed"], "packed")
        for name, change in (("paths-repeat", dict(csv_sha256="paths")),
                             ("packed-repeat", dict(probe="other")),
                             ("packed-short", dict(short_only=False)),
                             ("session-orc", dict(engine="interpreter")),
                             ("short", dict(baseline="wrong")),
                             ("paths", dict(cpus=[2]))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                verify_meta(meta | {name: meta[name] | change}, errors, "old")
