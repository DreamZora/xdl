"""Verify the IRQ edit fixtures and their cache and diagnostic checks."""
import unittest

from .edits import ACTIVE, BANKS, FULL, LANE, SAMPLES, project, sweep, verify, workload


class IrqEdits(unittest.TestCase):
    def test_independent_readback_and_claim_order(self):
        normal = list(sweep(BANKS))
        drain = list(sweep(BANKS, latched=True, drain=True, spare=True))
        self.assertEqual(len(normal), SAMPLES)
        self.assertEqual([after["pending"] for _, after, _ in normal[1:]],
                         [1 << i for i in range(BANKS)])
        self.assertTrue(all(not pre["pending"] for _, _, pre in normal[1:]))
        self.assertEqual([p["spare"] for p, _, _ in drain], [i % 2 for i in range(SAMPLES)])
        self.assertEqual([pre["winner"] for _, _, pre in drain[1:]], list(range(31, 1024, 32)))
        self.assertTrue(all(pre["accepted"] and pre["pending"] == FULL and after["pending"] == LANE-1
                            for _, after, pre in drain[1:]))
        self.assertEqual(drain[-1][1]["irq"], 0)
        self.assertEqual(drain[-1][1]["accepted"], 0)

    def test_workload_restores_original_files_and_expectations(self):
        initial, *changes = workload(project(BANKS))
        self.assertEqual(len(changes), 10)
        self.assertEqual(changes[-1][1], initial[1])
        cases = {name: files for name, files, _ in changes}
        self.assertEqual(cases["stale_expected"]["read.jsonl"], initial[1]["read.jsonl"])
        self.assertNotEqual(cases["shared_reset"]["read.jsonl"], initial[1]["read.jsonl"])
        self.assertEqual(cases["shared_reset"], cases["repair_expected"])
        self.assertEqual(cases["shared_reset"], cases["repair_leaf"])

    def test_reset_diverges_at_first_edge(self):
        event = dict(index=1, phase="after", signal="pending", expected=0, actual=FULL)
        reply = dict(ok=False, diagnostic=dict(code="E_MISMATCH", event=event), trace=[])
        verify("stale_expected", "E_MISMATCH", reply)
        event["phase"] = "before"
        with self.assertRaisesRegex(ValueError, "wrong first divergence"):
            verify("stale_expected", "E_MISMATCH", reply)

    def test_hierarchy_of_faulting_cell(self):
        d = dict(code="E_NAME", instance="IrqTree.group0.line0",
                 primary=dict(file="IrqCell.xum"), secondary=dict(file="IrqBank.xum"))
        verify("broken_leaf", "E_NAME", dict(ok=False, diagnostic=d))
        d["instance"] = "IrqTree.group0"
        with self.assertRaisesRegex(ValueError, "wrong cell context"):
            verify("broken_leaf", "E_NAME", dict(ok=False, diagnostic=d))

    def test_budget_rebind_without_plan_rebuild(self):
        timing = dict(io_budgets=[dict(port="claim", max_ns="6/5")], clock_bindings=[{}]*1056)
        summary = dict(status="ok", engine="interpreter", samples=SAMPLES, checked=SAMPLES)
        reply = dict(ok=True, rebuilt=[], reused=sorted(ACTIVE), timing_rebound=True,
                     plan_reused=True, artifacts=dict(timing=timing), trace=[{}]*SAMPLES+[summary])
        verify("budget", set(), reply)
        with self.assertRaisesRegex(ValueError, "unexpected invalidation"):
            verify("budget", set(), reply | {"plan_reused": False})
        timing["clock_bindings"].pop()
        with self.assertRaisesRegex(ValueError, "wrong clock fanout"):
            verify("budget", set(), reply)
        timing["io_budgets"][0]["max_ns"] = "11/10"
        with self.assertRaisesRegex(ValueError, "stale budget"):
            verify("budget", set(), reply)
