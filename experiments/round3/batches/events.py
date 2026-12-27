"""Compare the built-in sticky completion check and a pulse-aware caller policy."""
from ...round1.monitor.properties import Event
from ...round2.monitor import check
from .oracle import length


def decode(rows):
    def add_last(pins):
        return pins if pins is None else dict(pins, tail=(pins["word_out"] >> 17) & 1)
    return [(pins, add_last(after), add_last(before)) for pins, after, before in rows]


class Bytes:
    def __call__(self, edge, ref, take, give):
        for phase in ("before", "after"):
            Event("byte", phase, "part_valid", tuple((phase, pin) for pin in (
                "part_tag", "part_byte", "part_last", "part_ready"))).compare(edge, ref)
            Event("saved", phase, "half", ((phase, "partial"),)).compare(edge, ref)
        released = edge.before["part_valid"] & edge.before["part_ready"]
        return length(edge.pins["word_in"]) if take else 0, released, edge.pins["permit"]


class Pulse(Bytes):
    def __call__(self, edge, ref, take, give):
        balance = super().__call__(edge, ref, take, give)
        edge.check("pulse", "before", "done", ref.before["done"])
        edge.check("pulse", "after", "done", give and edge.before["tail"])
        return balance


STICKY = check.Binding("word", ("word_out",), "tail", "byte", 2, Bytes, "done")
PULSE = check.Binding("word", ("word_out",), "tail", "byte", 2, Pulse)
