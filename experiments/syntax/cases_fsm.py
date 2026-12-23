"""Reference traces for overlapping matches and two-way round-robin arbitration."""

from itertools import product


def detector():
    # Exhaust all five-bit inputs, including the shortest overlap, 10101.
    for word in product((0, 1), repeat=5):
        yield {"rst": 1, "serial_in": 1}, {"hit": 0}
        history = ()
        for bit in word:
            history = (*history[-2:], bit)
            yield {"rst": 0, "serial_in": bit}, {"hit": int(history == (1, 0, 1))}


def arbiter():
    # Reset even under contention. Move the winner to the tail after each grant.
    for masks in ([3] * 11, [1, 0, 0, 3, 2, 0, 3], *product(range(4), repeat=3)):
        yield {"rst": 1, "req_a": 1, "req_b": 1}, {"grant_a": 0, "grant_b": 0}
        order = [0, 1]
        for mask in masks:
            requests = (mask & 1, mask >> 1)
            winner = next((i for i in order if requests[i]), None)
            if winner is not None:
                order.remove(winner)
                order.append(winner)
            yield (
                {"rst": 0, "req_a": requests[0], "req_b": requests[1]},
                {"grant_a": int(winner == 0), "grant_b": int(winner == 1)},
            )


def cases():
    yield "detect101", {}, list(detector())
    yield "arbiter", {}, list(arbiter())
