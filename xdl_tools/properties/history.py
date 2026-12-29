"""Clocked assertions on public pins. Each check starts with fresh obligations."""
from collections import deque
from dataclasses import dataclass

from ..verify.formal import interface


def names(value):
    if isinstance(value, str):
        value = (value,)
    if (not isinstance(value, (tuple, list)) or not value
            or not all(isinstance(name, str) and name for name in value)):
        raise ValueError("expected one or more pin names")
    return tuple(value)


def positive(value, key):
    if type(value) is not int or value < 1:
        raise ValueError(f"{key} must be a positive number of cycles")


def bind(command, reset, *, bits=(), fields=(), cancel=None):
    top = interface(command)
    if not top.clock or top.reset != reset:
        raise ValueError("expected a single rising clock and the specified synchronous reset")
    data = top.data | top.outputs
    controls = tuple(bits) if cancel is None else (*bits, cancel)
    for pin in controls:
        if pin == reset or data.get(pin) != 1:
            raise ValueError(f"expected a one-bit data pin, got {pin!r}")
    for pin in fields:
        if pin == reset or pin not in data:
            raise ValueError(f"expected a data pin, got {pin!r}")
    return top


def paired(command, reset, bits, source, destination, cancel):
    top = bind(command, reset, bits=bits, fields=(source, destination), cancel=cancel)
    data = top.data | top.outputs
    if data[source] != data[destination]:
        raise ValueError(f"pin widths differ: {source} and {destination}")
    return top


def samples(frames, reset, cancel):
    """A reset or cancellation discards old obligations and suppresses this edge."""
    for frame in frames:
        if frame.inputs[reset]:
            yield frame.step, None
            continue
        pins = frame.inputs | frame.before
        yield frame.step, None if cancel and pins[cancel] else pins


def failure(step, start, pin, expected, actual, reason):
    return dict(sample=step, triggered_at=start, phase="before", signal=pin,
                expected=expected, actual=actual, reason=reason)


def verdict(first, triggered, checked, pending):
    if first:
        return "counterexample"
    if pending:
        return "pending"
    if not triggered:
        return "not_triggered"
    return "sampled" if checked else "unobserved"


@dataclass(frozen=True)
class Cover:
    """Count simultaneous assertions of the selected bits."""
    pins: tuple[str, ...]
    reset: str = "rst"

    def __post_init__(self):
        object.__setattr__(self, "pins", names(self.pins))

    def bind(self, command):
        return bind(command, self.reset, bits=self.pins)

    def check(self, frames):
        hits = 0
        first_hit = None
        for step, pins in samples(frames, self.reset, None):
            if pins and all(pins[pin] for pin in self.pins):
                hits += 1
                first_hit = first_hit or step
        return dict(status="covered" if hits else "not_triggered", hits=hits,
                    first_hit=first_hit, first=None)


@dataclass(frozen=True)
class AssertPin:
    """A same-edge implication: while all trigger pins are high, check a bit pattern."""
    signal: str
    equals: int = 1
    trigger: tuple[str, ...] = ()
    reset: str = "rst"
    cancel: str | None = None

    def __post_init__(self):
        if type(self.equals) is not int or self.equals < 0:
            raise ValueError("expected a nonnegative bit pattern")
        if self.trigger != ():
            object.__setattr__(self, "trigger", names(self.trigger))

    def bind(self, command):
        top = bind(command, self.reset, bits=self.trigger, fields=(self.signal,), cancel=self.cancel)
        if self.equals.bit_length() > (top.data | top.outputs)[self.signal]:
            raise ValueError(f"expected value does not fit {self.signal}")
        return top

    def check(self, frames):
        checked = 0
        first = None
        for step, pins in samples(frames, self.reset, self.cancel):
            if pins and all(pins[pin] for pin in self.trigger):
                checked += 1
                if pins[self.signal] != self.equals:
                    first = failure(step, step, self.signal, self.equals, pins[self.signal], "assert")
                    break
        return dict(status=verdict(first, checked, checked, False), checked=checked, first=first)


def history(rule, frames):
    saved = deque()
    triggered = checked = cancelled = 0
    first = None
    for step, pins in samples(frames, rule.reset, rule.cancel):
        if pins is None:
            cancelled += len(saved)
            saved.clear()
            continue
        if saved and step - saved[0][0] == rule.cycles:
            start, previous = saved.popleft()
            checked += 1
            for pin, want in zip(rule.targets, previous, strict=True):
                if pins[pin] != want:
                    first = failure(step, start, pin, want, pins[pin], rule.reason)
                    break
            if first:
                break
        if rule.triggered(pins):
            triggered += 1
            saved.append((step, tuple(pins[pin] for pin in rule.sources)))
    # Unconditional past is a rolling comparison: the last N samples are
    # history for future comparisons, not an obligation beyond this trace.
    if isinstance(rule, Past) and not rule.trigger:
        return dict(status=verdict(first, triggered, checked, False), first=first,
                    triggered=triggered, checked=checked)
    return dict(status=verdict(first, triggered, checked, saved), first=first,
                triggered=triggered, checked=checked, cancelled=cancelled,
                pending=[step for step, _ in saved])


@dataclass(frozen=True)
class Past:
    """Capture source when triggered and compare destination exactly N edges later."""
    source: str
    destination: str
    cycles: int = 1
    trigger: tuple[str, ...] = ()
    reset: str = "rst"
    cancel: str | None = None
    reason = "past"

    def __post_init__(self):
        positive(self.cycles, "cycles")
        if self.trigger != ():
            object.__setattr__(self, "trigger", names(self.trigger))

    def bind(self, command):
        return paired(command, self.reset, self.trigger, self.source, self.destination, self.cancel)

    @property
    def sources(self):
        return (self.source,)

    @property
    def targets(self):
        return (self.destination,)

    def triggered(self, pins):
        return all(pins[pin] for pin in self.trigger)

    def check(self, frames):
        return history(self, frames)


@dataclass(frozen=True)
class Stable:
    """A stalled offer must remain valid and unchanged through the next sample."""
    valid: str
    ready: str
    fields: tuple[str, ...]
    reset: str = "rst"
    cancel: str | None = None
    cycles = 1
    reason = "stable"

    def __post_init__(self):
        object.__setattr__(self, "fields", names(self.fields))

    def bind(self, command):
        return bind(command, self.reset, bits=(self.valid, self.ready),
                    fields=self.fields, cancel=self.cancel)

    @property
    def sources(self):
        return (self.valid, *self.fields)

    @property
    def targets(self):
        return self.sources

    def triggered(self, pins):
        return pins[self.valid] and not pins[self.ready]

    def check(self, frames):
        return history(self, frames)


@dataclass(frozen=True)
class Ordered:
    """Check one-for-one FIFO transfers. A response always refers to an older request."""
    in_id: str
    out_id: str
    accept: tuple[str, ...]
    deliver: tuple[str, ...]
    within: int | None = None
    reset: str = "rst"
    cancel: str | None = None

    def __post_init__(self):
        object.__setattr__(self, "accept", names(self.accept))
        object.__setattr__(self, "deliver", names(self.deliver))
        if self.within is not None:
            positive(self.within, "within")

    def bind(self, command):
        return paired(command, self.reset, self.accept + self.deliver,
                      self.in_id, self.out_id, self.cancel)

    def check(self, frames):
        queue = deque()
        accepted = delivered = cancelled = peak = 0
        first = None
        for step, pins in samples(frames, self.reset, self.cancel):
            if pins is None:
                cancelled += len(queue)
                queue.clear()
                continue
            if all(pins[k] for k in self.deliver):
                actual = pins[self.out_id]
                if not queue:
                    first = failure(step, None, self.out_id, None, actual, "unexpected")
                    break
                start, expected = queue[0]
                if actual != expected:
                    first = failure(step, start, self.out_id, expected, actual, "order")
                    break
                delivered += 1
                queue.popleft()
            elif queue and self.within is not None and step - queue[0][0] >= self.within:
                start, expected = queue[0]
                first = failure(step, start, self.out_id, expected, None, "deadline")
                break
            if all(pins[k] for k in self.accept):
                queue.append((step, pins[self.in_id]))
                accepted += 1
                peak = max(peak, len(queue))
        return dict(status=verdict(first, accepted, delivered, queue), first=first,
                    accepted=accepted, delivered=delivered, cancelled=cancelled, peak=peak,
                    pending=[ident for _, ident in queue])
