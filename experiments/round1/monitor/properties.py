"""Small trace predicates. No hardware or protocol names belong in this file."""
from dataclasses import dataclass


class Difference(ValueError):
    def __init__(self, sample, rule, phase, field, expected, actual):
        self.rule = rule
        self.key = sample, phase, field, expected, actual
        super().__init__(f"sample {sample} {rule} {phase}.{field} expected={expected} actual={actual}")


@dataclass(frozen=True)
class Edge:
    sample: int
    pins: dict
    after: dict
    before: dict | None

    def read(self, phase, field):
        if phase not in ("before", "after"):
            raise ValueError(phase)
        return getattr(self, phase)[field]

    def check(self, rule, phase, field, expected):
        actual = self.read(phase, field)
        if actual != expected:
            raise Difference(self.sample, rule, phase, field, expected, actual)


@dataclass(frozen=True)
class Event:
    """Compare presence first. Payload can span both sides of the selected edge."""
    name: str
    phase: str
    valid: str
    fields: tuple[tuple[str, str], ...]

    def compare(self, edge, reference):
        active = reference.read(self.phase, self.valid)
        edge.check(self.name, self.phase, self.valid, active)
        if active:
            for phase, field in self.fields:
                edge.check(self.name, phase, field, reference.read(phase, field))
        return active


class Hold:
    """An unaccepted offer must survive this update and the next sample."""
    def __init__(self, valid, ready, payload):
        self.valid, self.ready = valid, ready
        self.fields = (valid, *payload)
        self.saved = {}

    def step(self, edge, cancel):
        if cancel:
            self.saved.clear()
            return 0
        for field, old in self.saved.items():
            edge.check("hold", "before", field, old)
        self.saved.clear()
        if edge.before[self.valid] and not edge.pins[self.ready]:
            for field in self.fields:
                self.saved[field] = edge.before[field]
                edge.check("hold", "after", field, self.saved[field])
        return bool(self.saved)


class Balance:
    """Retire existing units before allowing a simultaneous refill."""
    def __init__(self, bound):
        if bound <= 0:
            raise ValueError(bound)
        self.bound = bound
        self.pending = self.cancelled = self.received = self.delivered = 0
        self.consecutive = self.max_wait = self.drains = 0

    def reset(self):
        self.cancelled += self.pending
        self.pending = self.consecutive = 0

    def step(self, sample, received, delivered, drain):
        if min(received, delivered) < 0 or delivered > self.pending:
            raise Difference(sample, "balance", "before", "delivered",
                             f"0..{self.pending}", delivered)
        waiting = self.pending
        self.received += received
        self.delivered += delivered
        self.pending += received - delivered
        if drain and waiting and not received:
            self.consecutive += 1
            self.max_wait = max(self.max_wait, self.consecutive)
            if not self.pending:
                self.drains += 1
                self.consecutive = 0
            elif self.consecutive >= self.bound:
                raise Difference(sample, "drain", "after", "pending", 0, self.pending)
        else:
            self.consecutive = 0

    def status(self):
        if self.pending:
            return "inconclusive"
        return "observed" if self.drains else "untriggered"


def require_coverage(counts):
    missing = [key for key, n in counts.items() if not n]
    if missing:
        raise ValueError("untriggered: " + ", ".join(missing))
