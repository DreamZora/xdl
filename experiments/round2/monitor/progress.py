"""Progress under an explicit drain premise. Counts are in caller-defined units."""
from ...round1.monitor.properties import Balance, Difference


class Progress:
    """An obligation begins with old work and no refill. A break restarts the clock."""
    def __init__(self, bound):
        self.units = Balance(bound)
        self.breaks = self.disabled = self.attempts = 0
        self.last = "untriggered"

    def cancel(self):
        if self.units.pending:
            self.last = "cancelled"
        self.units.reset()

    def step(self, sample, credit, debit, premise):
        ledger = self.units
        prior = ledger.pending
        draining = premise and not credit
        if prior and not draining:
            self.disabled += 1
            self.breaks += int(ledger.consecutive > 0)
        if prior and draining and not ledger.consecutive:
            self.attempts += 1
        try:
            ledger.step(sample, credit, debit, draining)
        except Difference as failure:
            self.last = "timeout" if failure.rule == "drain" else "imbalance"
            raise
        if ledger.pending:
            self.last = "incomplete" if ledger.consecutive else "premise_absent"
        elif prior and draining:
            self.last = "observed"
        elif prior:
            self.last = "premise_absent"

    def report(self):
        ledger = self.units
        if ledger.pending or not ledger.drains:
            raise ValueError(f"drain {self.last}, {ledger.pending} pending")
        return dict(bound=ledger.bound, credited=ledger.received, debited=ledger.delivered,
                    cancelled=ledger.cancelled, attempts=self.attempts, drains=ledger.drains,
                    peak_wait=ledger.max_wait, premise_absent=self.disabled, breaks=self.breaks)
