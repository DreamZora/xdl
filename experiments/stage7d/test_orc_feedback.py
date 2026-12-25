"""Reject plausible but incomparable feedback measurements."""

from io import BytesIO
from types import SimpleNamespace
import unittest

from .orc_feedback import exchange, expected, MODES, ORDERS, read_case


class FeedbackTest(unittest.TestCase):
    def test_reuse_and_trace(self):
        trace = b'[{"engine":"orc"}]}\n'
        header = (b'{"version":1,"ok":true,"rebuilt":[],"reused":["Counter"],'
                  b'"plan_reused":true,"trace":')
        for body, valid in ((header + trace, True),
                            (header + trace.replace(b'orc', b'interpreter'), False),
                            (header + trace[:-1], False),
                            (header.replace(b'["Counter"]', b'[]') + trace, False),
                            (header.replace(b':true,"trace"', b':false,"trace"') + trace, False)):
            process = SimpleNamespace(stdin=BytesIO(), stdout=BytesIO(body))
            if valid:
                self.assertGreater(exchange(process, b"request", trace, True), 0)
            else:
                with self.assertRaises(ValueError):
                    exchange(process, b"request", trace, True)
        with self.assertRaises(ValueError):
            expected(b'{"engine":"interpreter"}')

    def test_missing_reordered_and_changed_measurements(self):
        ref = dict(samples=2, vector_sha256="ab")
        rows = [dict(case="test", mode=m, round=str(i+1), samples="2",
                     vector_sha256="ab", cli_ns="15", peak_kib="8", session_ns="9")
                for i, order in enumerate(ORDERS) for m in order]
        groups = read_case(iter(rows), 0, "test", ref, 6)
        self.assertEqual([len(groups[m]) for m in MODES], [6]*3)
        for bad in (rows[:-1], rows[::-1], rows[1:] + rows[:1],
                    *([rows[0] | {k: v}, *rows[1:]] for k, v in
                      (("samples", "3"), ("session_ns", "0"), ("vector_sha256", "xx"),
                       ("round", "2"), ("mode", "orc"), ("peak_kib", "-2")))):
            with self.assertRaises(ValueError):
                read_case(iter(bad), 0, "test", ref, 6)

    def test_archives_cannot_mix_engines_or_candidates(self):
        from .summary_3 import RUNS, check
        meta = {k: dict(cpus=[1], processor="amd", kernel="test", python="3",
                        compiler="jit", version="v", engine="orc") for k in RUNS}
        for name in ("replay", "feedback"):
            meta[name].update(time_sha256="time", cases={"case": 0})
        meta["replay"]["probe"] = "replay"
        meta["edits"]["probe"] = "edits"
        meta["feedback"]["standalone"] = "static"
        meta["short"].update(candidate="static", baseline="old", versions=["v", "v"])
        check(meta)
        for name, bad in (("session40", dict(engine="interpreter")),
                          ("session6", dict(compiler="static")),
                          ("short", dict(candidate="other")),
                          ("edits", dict(cpus=[2])),
                          ("feedback", dict(cases={"case": 1}))):
            with self.assertRaises(ValueError):
                check(meta | {name: meta[name] | bad})
