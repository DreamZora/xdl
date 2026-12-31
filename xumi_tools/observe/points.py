"""Sample order, conditional fields and known-bit observations."""

from dataclasses import dataclass


class Difference(AssertionError):
    """A property failed. Invalid data and malformed bindings raise ordinary errors instead."""

    def __init__(self, sample, phase, field, expected, actual, rule, **masks):
        self.key = sample, phase, field, expected, actual
        self.rule = rule
        self.masks = masks
        super().__init__(f"E_OBSERVE sample {sample} {phase}.{field} [{rule}] "
                         f"expected {expected}, got {actual}" + (f" {masks}" if masks else ""))


def bit(value):
    if type(value) is not int or value not in (0, 1):
        raise ValueError(f"expected a known bit, got {value!r}")
    return value


def _masked(word, width):
    if not isinstance(word, dict) or word.keys() != {"value", "known"}:
        raise ValueError("expected value and known masks from --known-bits")
    value, known = word["value"], word["known"]
    if (type(width) is not int or width <= 0 or type(value) is not int
            or type(known) is not int or not 0 <= value <= known < 1 << width or value & ~known):
        raise ValueError(f"invalid {width}-bit masked value {word!r}")
    return value, known


@dataclass(frozen=True)
class Point:
    sample: int
    phase: str
    inputs: dict
    observed: dict
    reference: dict
    reset: int

    def expect(self, rule, field, expected):
        """Compare known, unsigned integers. A null port is insufficient evidence."""
        value = self.observed[field]
        if type(value) is not int or type(expected) is not int or min(value, expected) < 0:
            raise ValueError(f"{field} requires known unsigned values")
        if value != expected:
            raise Difference(self.sample, self.phase, field, expected, value, rule)

    def match(self, rule, fields, *, valid=None, inactive="compare"):
        """Check presence even if payload is ignored. Return the firing condition."""
        if inactive not in ("zero", "compare", "ignore") or not fields:
            raise ValueError("expected fields and an explicit inactive policy")
        active = 1
        if valid is not None:
            active = bit(self.reference[valid])
            self.expect(rule, valid, active)
        for field in fields:
            if active or inactive == "compare":
                self.expect(rule, field, self.reference[field])
            elif inactive == "zero":
                self.expect(f"{rule}.inactive", field, 0)
        return active

    def known(self, field, width):
        """Report three disjoint masks in port-local, least-significant-bit coordinates."""
        want, got = self.reference[field], self.observed[field]
        expected, old = _masked(want, width)
        actual, new = _masked(got, width)
        if want != got:
            raise Difference(self.sample, self.phase, field, want, got, "known",
                             lost=old & ~new, gained=new & ~old,
                             changed=(expected ^ actual) & old & new)


def points(actual, expected, *, reset):
    """Join (inputs, after, before) rows and visit scored phases in temporal order.

    A trace starts with synchronous active-high reset. Only that first pre-edge
    sample is unscored. Later reset edges still expose the previous state.
    """
    if not actual or len(actual) != len(expected):
        raise ValueError("expected nonempty traces of equal length")
    for i, ((inputs, post, pre), (stimuli, after, before)) in enumerate(zip(actual, expected), 1):
        cancel = bit(inputs[reset])
        if inputs != stimuli or (i == 1 and not cancel):
            raise ValueError(f"stimulus mismatch or missing initial reset at {i}")
        for phase, observed, reference in (("before", pre, before), ("after", post, after)):
            if i == 1 and phase == "before":
                continue
            if not isinstance(observed, dict) or not isinstance(reference, dict):
                raise ValueError(f"missing {phase} sample at {i}")
            yield Point(i, phase, inputs, observed, reference, cancel)
