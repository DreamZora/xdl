"""Verify both interleaved latency archives and the corresponding reuse records."""
import json
import unittest

from . import EDITS, FORMS, HERE, ORDER, STEPS
from .measure import manifest, summary


class Pairing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runs = [json.loads((HERE/name).read_bytes()) for name in ("first.json", "second.json")]

    def test_distribution(self):
        keys = {f"{t}/{m}/{f}" for t in EDITS for m in ("check", "sv") for f in FORMS}
        prior = self.runs[0]
        for data in self.runs:
            self.assertEqual(data["sources"], manifest())
            self.assertEqual(data["compiler"], prior["compiler"])
            self.assertEqual(data["host"]["cpu"], prior["host"]["cpu"])
            self.assertEqual(set(data["ns"]), keys)
            self.assertEqual(data["proof"], prior["proof"])
            self.assertEqual(set(data["proof"]), keys)
            self.assertEqual(data["median_ns"], summary(data["ns"]))
            for rows in data["ns"].values():
                self.assertEqual(len(rows), 60)
                self.assertEqual(len(rows) % len(ORDER), 0)
                self.assertTrue(all(len(r) == len(STEPS) and min(r) > 0 for r in rows))

    def test_clean_restore_and_scope(self):
        names = dict(product="Product", filter="Filter", frames="FrameTags")
        for key, events in self.runs[0]["proof"].items():
            task, mode, form = key.split("/")
            self.assertEqual(list(events), list(STEPS))
            for event in ("same", "recover"):
                self.assertEqual(events[event]["rebuilt"], [])
                self.assertIn(names[task], events[event]["reused"])
            for event in ("deeper", "back"):
                self.assertIn(names[task], events[event]["rebuilt"])
                self.assertEqual(len(events[event]["reused"]), int(form == "generated"))
            self.assertNotIn("rebuilt", events["bad"])
            for event in ("change", "restore"):
                self.assertEqual(events[event]["rebuilt"], [names[task]])
            for event in ("same", "recover", "restore"):
                self.assertEqual(events[event]["result"], events["back"]["result"])
            if mode == "sv":
                self.assertNotEqual(events["change"]["result"], events["back"]["result"])
                self.assertNotEqual(events["deeper"]["result"], events["back"]["result"])
