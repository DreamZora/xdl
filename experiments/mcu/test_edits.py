"""Check the boundaries of the short MCU edit experiment without external tools."""
import json
import unittest

from .edits import ACTIVE, PREFIX, boot, verify


class McuEdits(unittest.TestCase):
    def test_prefix_tracks_new_reset_and_preserves_reference_rows(self):
        rows = [({"rst": int(n == 0)}, {"gpio_out": 0}, {"gpio_out": 0}) for n in range(PREFIX)]
        trace = [json.loads(s) for s in boot(rows, gpio=42, extra=True).splitlines()]
        self.assertNotIn("before", trace[0])
        self.assertEqual(trace[0]["expect"]["gpio_out"], 42)
        self.assertEqual(trace[1]["before"]["gpio_out"], 42)
        self.assertEqual([r["inputs"]["spare"] for r in trace], [i % 2 for i in range(PREFIX)])
        self.assertEqual(rows[1], ({"rst": 0}, {"gpio_out": 0}, {"gpio_out": 0}))
        rows[-1][1]["gpio_out"] = 1
        with self.assertRaisesRegex(ValueError, "GPIO activity"):
            boot(rows)

    def test_first_gpio_readback_failure_is_at_reset(self):
        event = dict(index=1, phase="after", signal="gpio_out", expected=0, actual=42)
        reply = dict(ok=False, diagnostic=dict(code="E_MISMATCH", event=event), trace=[])
        verify("stale_expected", "E_MISMATCH", reply)
        event["index"] = 2
        with self.assertRaisesRegex(ValueError, "wrong first divergence"):
            verify("stale_expected", "E_MISMATCH", reply)

    def test_rebuilding_every_caller_fails_for_budget_only_edit(self):
        reply = dict(ok=True, rebuilt=["Mcu"], reused=sorted(ACTIVE - {"Mcu"}),
                     timing_rebound=True, plan_reused=False)
        with self.assertRaisesRegex(ValueError, "unexpected dependency invalidation"):
            verify("budget", set(), reply)

    def test_moving_the_budget_requires_an_updated_report(self):
        stale = {"io_budgets": [dict(port="gpio_in", max_ns="11/10")]}
        reply = dict(ok=True, rebuilt=[], reused=sorted(ACTIVE), timing_rebound=True,
                     plan_reused=True, artifacts=dict(timing=stale))
        with self.assertRaisesRegex(ValueError, "stale input budget"):
            verify("budget", set(), reply)
