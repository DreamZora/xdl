"""Reject stale cache metadata, a wrong first error and aliased instance counts."""
import unittest

from .measure import affected, checksum, inventory, verify


class CostChecks(unittest.TestCase):
    def test_shared_leaf_rebuilds_both_parents(self):
        graph = {"Top": {"a": "A", "b": "B", "aux": "Other"},
                 "A": {"s": "Leaf"}, "B": {"s": "Leaf"}, "Leaf": {}, "Other": {}}
        self.assertEqual(affected(graph, "Leaf"), {"Top", "A", "B", "Leaf"})
        self.assertEqual(affected(graph, "A"), {"A", "Top"})
        with self.assertRaises(ValueError):
            affected(graph, "Unused")

    def test_each_call_has_separate_storage(self):
        graph = {"Top": {"a": "Stage", "b": "Stage"}, "Stage": {}}
        stages = {k: dict(module=k, instances={n: dict(definition=v) for n, v in children.items()},
                          nodes=[], signals={}) for k, children in graph.items()}
        stages["Stage"]["signals"]["r"] = dict(role="register", width=9)
        paths = {"Top": "Top", "Top.a": "Stage", "Top.b": "Stage"}
        mapping = dict(top="Top", definitions=stages, paths=paths, sources={"abc": checksum("one")})
        ir = dict(definitions=stages)
        counts = inventory(ir, mapping, {"abc": "one"}, graph)
        self.assertEqual((counts["registers"], counts["register_bits"]), (2, 18))
        with self.assertRaisesRegex(ValueError, "stale sources"):
            inventory(ir, mapping, {"abc": "other"}, graph)
        del paths["Top.b"]
        with self.assertRaisesRegex(ValueError, "child expansion"):
            inventory(ir, mapping, {"abc": "one"}, graph)

    def test_invalid_reuse_and_stale_trace(self):
        good = dict(ok=True, top="Top", artifacts={}, reused=["Child"], rebuilt=["Top"],
                    timing_rebound=True, plan_reused=False, trace=[dict(sample=1)])
        args = ("Top", {"Child", "Top"}, {"Top"}, good["trace"])
        verify(good, *args)
        for bad in [dict(plan_reused=True), dict(rebuilt=[]), dict(reused=[]),
                    dict(timing_rebound=False), dict(trace=[]), dict(trace=[dict(sample=True)])]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                verify(good | bad, *args)

    def test_fault_signal_phase_location_and_prefix(self):
        event = dict(index=2, phase="before", signal="data", expected=0, actual=1)
        source = dict(file="Top.xdl", line=8, column=24, end_column=29)
        diag = dict(code="E_MISMATCH", instance="Top", event=event,
                    primary=source, secondary=dict(file="short.jsonl", line=2))
        good = dict(ok=False, diagnostic=diag, trace=[dict(sample=1)])
        args = ("Top", {"Top"}, None, [dict(sample=1), dict(sample=2)], (event, source))
        verify(good, *args)
        for bad in [dict(event=event | dict(signal="ready")), dict(event=event | dict(phase="after")),
                    dict(primary=source | dict(column=1)), dict(secondary=dict(file="short.jsonl", line=3))]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                verify(good | dict(diagnostic=diag | bad), *args)
        with self.assertRaises(ValueError):
            verify(good | dict(trace=[]), *args)
