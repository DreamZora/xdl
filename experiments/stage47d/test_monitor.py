"""Protocol tests independent of the compiler and of project reference models."""

from copy import deepcopy
import unittest

from xumi_tools.contracts.monitor import Contract, binding, inspect


def port(name="rx", kind="bit", width=1):
    return dict(type=kind, width=width, domain=name)


SPEC = Contract("present", "ready", ["value"])
SIGNATURE = dict(
    inputs=dict(clk=port(None, "clock"), reset=port(None, "reset"), ready=port(),
                offer=port(), tag=port(kind="uint[8]", width=8)),
    outputs=dict(present=port(), value=port(kind="uint[8]", width=8), space=port()),
    domains=dict(rx=dict(clock="clk", edge="rising", reset=dict(
        mode="sync", signal="reset", active_high=True, release_stages=0))))


def request(reset, ready, offer=0, tag=0):
    return dict(inputs=dict(reset=reset, ready=ready, offer=offer, tag=tag))


def outputs(value):
    return dict(present=int(value != 0), value=value, space=1)


def review(spec=SPEC, *, observations=(0, 7, 7, 0), last=()):
    rows = [request(1, 0), request(0, 1, 1, 7), request(0, 0), request(1, 1), *last]
    trace = [dict(before=outputs(observations[i-1]) if i else None, after=outputs(value))
             for i, value in enumerate(observations)]
    return inspect(SIGNATURE, spec, "sim", rows, trace)


class Monitor(unittest.TestCase):
    def test_held_then_cancelled(self):
        report = review()
        self.assertEqual(report["status"], "sampled")
        self.assertFalse(report["open_hold"])
        self.assertEqual(report["counts"]["cancel"], 1)
        self.assertEqual(report["counts"]["delivered"], 0)
        self.assertEqual(report["counts"]["hold"], 1)

    def test_valid_payload_and_cancellation(self):
        for series, fault, field, step in (
            ((0, 7, 0, 0), "hold", "present", 3),
            ((0, 7, 5, 0), "hold", "value", 3),
            ((0, 7, 7, 7), "cancel", "present", 4),
        ):
            r = review(observations=series)
            self.assertEqual(r["status"], "failed")
            f = r["first"]
            self.assertEqual((f["index"], f["phase"], f["rule"], f["field"]),
                             (step, "after", fault, field))

    def test_hidden_pending_and_late_resurrection(self):
        spec = Contract("present", "ready", ["value"], order=["offer", "space", "tag", "value"])
        # The item was accepted but never visible before synchronous cancellation.
        r = review(spec, observations=(0, 0, 0, 0, 7), last=(request(0, 1),))
        self.assertEqual((r["counts"]["cancelled_ids"], r["counts"]["cancel"]), (1, 1))
        self.assertEqual(r["first"]["rule"], "unexpected_offer")
        self.assertEqual(r["first"]["index"], 5)
        r = review(spec, observations=(0, 7, 7, 0, 0), last=(request(0, 1, 1, 4),))
        self.assertEqual((r["status"], r["pending_ids"]), ("incomplete", 1))

    def test_unknown_data(self):
        r = review(observations=(0, None, 7, 0))
        self.assertEqual(r["status"], "unknown")
        self.assertEqual(r["first"]["field"], "value")

    def test_sync_reset_keeps_old_offer_visible_but_cancels_delivery(self):
        rows = []
        observed = []
        for inputs, val in zip([request(1, 0), request(0, 1), request(0, 0), request(1, 1)],
                               (0, 7, 7, 0), strict=True):
            for level in (0, 1):
                rows.append(dict(inputs=dict(inputs["inputs"], clk=level)))
                prior = observed[-1]["after"] if observed else outputs(0)
                observed.append(dict(after=outputs(val) if level else prior))
        out = inspect(SIGNATURE, SPEC, "events", rows, observed)
        self.assertEqual(out["status"], "sampled")
        self.assertEqual((out["counts"]["delivered"], out["bound"]), (0, dict(edges=4, rows=8)))
        rows[-1]["inputs"]["ready"] ^= 1
        with self.assertRaisesRegex(ValueError, "stable"):
            inspect(SIGNATURE, SPEC, "events", rows, observed)

    def test_no_clock_alias(self):
        wrong = deepcopy(SIGNATURE)
        wrong["inputs"]["ready"]["domain"] = "tx"
        with self.assertRaisesRegex(ValueError, "domain rx"):
            binding(wrong, SPEC, "events")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            binding(SIGNATURE, Contract("present", "ready", ["value", "value"]), "sim")
