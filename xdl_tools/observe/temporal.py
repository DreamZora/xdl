"""Stateful assertions. Create fresh instances for each replay."""

from .points import Difference, bit


class Stream:
    """Check a registered offer through a stall. Return 1 only on a pre-edge transfer."""

    def __init__(self, valid, ready, fields, *, reset_valid=0):
        self.reset_valid = bit(reset_valid)
        self.valid, self.ready = valid, ready
        self.fields = (valid, *fields)
        self._held = {}
        self.stalls = self.delivered = self.cancelled_holds = 0

    def step(self, point):
        if point.phase == "after" and point.reset:
            point.expect("cancel", self.valid, self.reset_valid)
            return 0
        for field, value in self._held.items():
            point.expect("hold", field, value)
        if point.phase == "after":
            return 0
        if point.reset:
            self.cancelled_holds += int(bool(self._held))
            self._held.clear()
            return 0
        self._held.clear()
        if not bit(point.observed[self.valid]):
            return 0
        if bit(point.inputs[self.ready]):
            self.delivered += 1
            return 1
        self._held = {name: point.observed[name] for name in self.fields}
        self.stalls += 1
        return 0


class Completion:
    """Check a one-edge pulse (including adjacent triggers) or a level held until reset."""

    def __init__(self, field, mode):
        if mode not in ("pulse", "sticky"):
            raise ValueError("expected pulse or sticky")
        self.field, self.mode = field, mode
        self.level = self.triggers = 0

    def step(self, point, trigger=0):
        """Supply the causal event at 'before'. Reset overrides a simultaneous event."""
        if point.phase == "before":
            point.expect(self.mode, self.field, self.level)
            event = 0 if point.reset else bit(trigger)
            held = self.mode == "sticky" and not point.reset
            self.level = event | (self.level if held else 0)
            self.triggers += event
        else:
            if trigger:
                raise ValueError("completion trigger must use the before phase")
            if point.reset:
                self.level = 0
            point.expect(self.mode, self.field, self.level)


class Drain:
    """Bound the time to empty old work while a premise holds with no refill.

    Counters are in one caller-defined unit. No bypass of newly accepted work.
    A cut in the premise restarts the bound. It never erases the obligation.
    """

    def __init__(self, bound):
        if type(bound) is not int or bound < 1:
            raise ValueError("expected a positive edge bound")
        self.bound = bound
        self.pending = self.credited = self.debited = self.cancelled = 0
        self.attempts = self.breaks = self.drains = self.premise_absent = 0
        self.wait = self.peak_wait = 0
        self.status = "untriggered"

    def cancel(self):
        if self.pending:
            self.status = "cancelled"
        self.cancelled += self.pending
        self.pending = self.wait = 0

    def step(self, sample, *, credit, debit, premise):
        if type(credit) is not int or type(debit) is not int or min(credit, debit) < 0:
            raise ValueError("expected nonnegative integer counts")
        enabled = bit(premise) and not credit
        prior = self.pending
        if debit > prior:
            self.status = "imbalance"
            raise Difference(sample, "before", "debit", f"0..{prior}", debit, "balance")
        self.pending += credit - debit
        self.credited += credit
        self.debited += debit
        if not prior:
            if credit:
                self.status = "pending"
            return
        if not enabled:
            self.premise_absent += 1
            self.breaks += int(self.wait > 0)
            self.wait = 0
            self.status = "premise_absent"
            return
        self.attempts += int(not self.wait)
        self.wait += 1
        self.peak_wait = max(self.peak_wait, self.wait)
        if not self.pending:
            self.wait = 0
            self.drains += 1
            self.status = "observed"
        elif self.wait >= self.bound:
            self.status = "timeout"
            raise Difference(sample, "after", "pending", 0, self.pending, "drain")
        else:
            self.status = "incomplete"

    def report(self):
        """Return coverage, including non-conclusive end states. No implicit pass."""
        return vars(self).copy()
