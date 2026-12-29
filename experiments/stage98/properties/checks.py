"""Reusable two-state checks. Only observed pins enter these monitors."""

from collections import Counter

from xdl_tools.observe import Difference, Drain, Stream


def grants(trace, *, ready=None):
    """One-hot-or-zero grants for requested lanes. Pass ready for a held offer."""
    held = 0
    locked = Counter()
    winners = Counter()
    contests = Counter()
    for p in trace:
        value = p.observed["grant"]
        req = p.inputs["req"]
        if type(value) is not int:
            raise ValueError(f"unknown grant at {p.sample} {p.phase}")
        if held:
            p.expect("grant.hold", "grant", held)
        if value.bit_count() > 1:
            raise Difference(p.sample, p.phase, "grant", "one-hot or zero", value, "mutex")
        if not p.reset and value & ~req:
            raise Difference(p.sample, p.phase, "grant", f"subset of {req}", value, "source")
        if p.phase == "before":
            held = 0
            if p.reset or not value:
                continue
            lane = str(value.bit_length() - 1)
            if ready and not p.inputs[ready]:
                held = value
                locked[lane] += 1
            else:
                winners[lane] += 1
                if req.bit_count() > 1:
                    contests[lane] += 1
    return dict(winners=winners, contested=contests, locks=locked)


def stable(trace):
    stream = Stream("vo", "ro", ["dout"])
    for p in trace:
        stream.step(p)
    return dict(stalls=stream.stalls, delivered=stream.delivered,
                cancelled_holds=stream.cancelled_holds)


def debt(trace, *, capacity, accepts, compare_occupancy):
    """No bypass. Test bounded drain separately from immediate occupancy."""
    drain = Drain(capacity)
    replacements = 0
    for p in trace:
        if p.phase == "before":
            if p.reset:
                drain.cancel()
                continue
            debit = p.inputs["ro"] & p.observed["vo"]
            credit = accepts(p)
            replacements += int(bool(credit and debit))
            drain.step(p.sample, credit=credit, debit=debit, premise=p.inputs["ro"])
            if drain.pending > capacity:
                raise Difference(p.sample, "after", "pending", f"0..{capacity}",
                                 drain.pending, "overflow")
        elif compare_occupancy:
            p.expect("occupancy", "vo", int(bool(drain.pending)))
    return {**drain.report(), "replacements": replacements}


def admission(p):
    return p.observed["grant"].bit_count()


def enqueue(p):
    return p.inputs["vi"] & p.observed["ri"]
