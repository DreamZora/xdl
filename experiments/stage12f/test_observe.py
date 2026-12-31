"""Negative controls independent of the workload adapters."""

import unittest

from xumi_tools.observe import Completion, Difference, Drain, Point, Stream, points


def point(sample=2, phase="before", reset=0, ready=0, **signals):
    return Point(sample, phase, {"rst": reset, "ready": ready}, signals, signals, reset)


class ObservationTests(unittest.TestCase):
    def test_phases_include_later_reset_before(self):
        rows = [({"rst": 1}, {"x": 0}, None), ({"rst": 1}, {"x": 0}, {"x": 9})]
        self.assertEqual([(p.sample, p.phase, p.observed["x"]) for p in points(rows, rows, reset="rst")],
                         [(1, "after", 0), (2, "before", 9), (2, "after", 0)])
        for bad in [[], rows[:1], [({"rst": 0}, {}, None), rows[1]],
                    [rows[0], ({"rst": 1}, {}, None)]]:
            with self.assertRaises(ValueError):
                list(points(bad, rows, reset="rst"))

    def test_invalid_payload_policy_is_local(self):
        p = Point(5, "after", {}, {"v": 0, "y": 92}, {"v": 0, "y": 11}, 0)
        self.assertEqual(p.match("slot", ("y",), valid="v", inactive="ignore"), 0)
        for policy, expected in (("zero", 0), ("compare", 11)):
            with self.assertRaises(Difference) as caught:
                p.match("slot", ("y",), valid="v", inactive=policy)
            self.assertEqual(caught.exception.key, (5, "after", "y", expected, 92))
        with self.assertRaises(ValueError):
            p.match("slot", ("y",), valid="v", inactive="skip")
        with self.assertRaises(ValueError):
            point(y=None).expect("not-a-zero", "y", 0)

    def test_bit_masks_and_canonical_payloads(self):
        base = {"x": {"known": 0b110, "value": 0b110}}
        p = Point(8, "after", {}, {"x": {"known": 0b101, "value": 0}}, base, 0)
        with self.assertRaises(Difference) as caught:
            p.known("x", 3)
        self.assertEqual(caught.exception.masks, dict(lost=2, gained=1, changed=4))
        for bad in (None, {"known": 1, "value": 2}, {"known": 8, "value": 0},
                    {"known": 1, "value": True}):
            with self.assertRaises(ValueError):
                point(x=bad).known("x", 3)

    def test_adjacent_pulses_and_reset_priority(self):
        for mode, idle in (("pulse", 0), ("sticky", 1)):
            checker = Completion("done", mode)
            for k, old, trigger, new in ((2, 0, 1, 1), (3, 1, 1, 1), (4, 1, 0, idle)):
                checker.step(point(k, done=old), trigger)
                checker.step(point(k, "after", done=new))
            checker.step(point(5, reset=1, done=idle), 1)
            checker.step(point(5, "after", reset=1, done=0))
            self.assertEqual(checker.triggers, 2)
            with self.assertRaises(Difference):
                checker.step(point(6, done=1))
        with self.assertRaises(ValueError):
            Completion("done", "implicit")

    def test_reset_can_reissue_without_a_transfer(self):
        request = Stream("v", "ready", ("addr",), reset_valid=1)
        self.assertEqual(request.step(point(1, "after", reset=1, ready=1, v=1, addr=3)), 0)
        self.assertEqual(request.step(point(2, ready=1, v=1, addr=3)), 1)
        self.assertEqual(request.delivered, 1)
        with self.assertRaises(Difference):
            request.step(point(3, "after", reset=1, v=0))
        with self.assertRaises(ValueError):
            Stream("v", "ready", ("addr",), reset_valid=None)

    def test_stall_lasts_through_next_pre_edge(self):
        for phase in ("after", "before"):
            stream = Stream("v", "ready", ("x",))
            stream.step(point(v=1, x=9))
            if phase == "before":
                stream.step(point(2, "after", v=1, x=9))
            with self.assertRaises(Difference) as caught:
                stream.step(point(2 if phase == "after" else 3, phase, ready=1, v=1, x=0))
            self.assertEqual(caught.exception.rule, "hold")
        stream = Stream("v", "ready", ("x",))
        for p in (point(v=1, x=9), point(2, "after", v=1, x=9),
                  point(3, reset=1, ready=1, v=1, x=9), point(3, "after", reset=1, v=0, x=0)):
            self.assertEqual(stream.step(p), 0)
        self.assertEqual((stream.stalls, stream.delivered, stream.cancelled_holds), (1, 0, 1))


class ProgressTests(unittest.TestCase):
    def test_vacuity_interruptions_and_deadline(self):
        d = Drain(2)
        d.step(1, credit=0, debit=0, premise=1)
        self.assertEqual(d.status, "untriggered")
        d.step(2, credit=2, debit=0, premise=1)
        for n in range(3, 13):
            d.step(n, credit=0, debit=0, premise=0)
        self.assertEqual((d.status, d.attempts), ("premise_absent", 0))
        d.step(13, credit=0, debit=0, premise=1)
        self.assertEqual(d.status, "incomplete")
        d.step(14, credit=0, debit=0, premise=0)
        d.step(15, credit=0, debit=1, premise=1)
        d.step(16, credit=0, debit=1, premise=1)
        self.assertEqual((d.status, d.breaks, d.peak_wait, d.drains), ("observed", 1, 2, 1))
        d.step(17, credit=2, debit=0, premise=1)
        d.cancel()
        self.assertEqual((d.status, d.cancelled, d.pending), ("cancelled", 2, 0))

    def test_timeout_and_illegal_bypass(self):
        d = Drain(2)
        d.step(2, credit=2, debit=0, premise=1)
        d.step(3, credit=0, debit=0, premise=1)
        with self.assertRaises(Difference) as caught:
            d.step(4, credit=0, debit=1, premise=1)
        self.assertEqual(caught.exception.key, (4, "after", "pending", 0, 1))
        self.assertEqual(d.status, "timeout")
        with self.assertRaises(Difference) as caught:
            Drain(1).step(3, credit=1, debit=1, premise=0)
        self.assertEqual(caught.exception.rule, "balance")
        with self.assertRaises(ValueError):
            Drain(0)
