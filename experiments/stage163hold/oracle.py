"""A set of raised events, independent of the register expression in flag_bank."""
from itertools import product
from pathlib import Path
import json

HERE = Path(__file__).parent
CASES = json.loads((HERE / "plan.json").read_text())["mutants"]
SOURCES = ("pending.xum", "flag_bank.xum")
# rst, update, raised, spare, keep
TESTS = {
    "short": (3, [(1, 1, 3, 3, 7), (0, 1, 1, 1, 7), (0, 1, 2, 2, 7),
                  (0, 0, 0, 0, 0), (0, 1, 0, 0, 0)]),
    "separate": (3, [(1, 0, 0, 0, 0), (0, 1, 7, 2, 7), (0, 1, 0, 5, 2),
                     (0, 1, 2, 0, 0), (0, 1, 4, 1, 4)]),
    "wide": (5, [(1, 1, 7, 7, 31), (0, 1, 1, 1, 31), (0, 1, 16, 16, 31)]),
}
# First failures, specified before testing. Other trajectories must all match.
FIRST = {
    "priority": {"separate": (4, 2, 0)},
    "whole_word": {"separate": (3, 2, 7)},
    "hold": {"short": (4, 3, 0)},
    "reset": {key: (1, 0, 1) for key in TESTS},
    "reroute": {"separate": (2, 7, 2)},
    "bit_four": {"wide": (3, 17, 1)},
}


def observations(width, stimuli):
    def positions(word):
        return {i for i in range(width) if word >> i & 1}

    active = set()
    for index, (rst, update, raised, spare, keep) in enumerate(stimuli):
        row = {"inputs": dict(rst=rst, update=update, raised=raised, spare=spare, keep=keep)}
        if index:
            row["before"] = dict(flags=sum(1 << i for i in active), monitor=spare)
        if rst:
            active.clear()
        elif update:
            active.intersection_update(positions(keep))
            active.update(positions(raised))
        row["expect"] = dict(flags=sum(1 << i for i in active), monitor=spare)
        yield row


def transitions():
    # Sweep every 3-bit state and all inputs; the first edge resets,
    # then one edge loads each desired pre-state before the edge under test.
    yield 1, 0, 0, 0, 0
    for old, rst, update, raised, spare, keep in product(
            range(8), range(2), range(2), range(8), range(8), range(8)):
        yield 0, 1, old, 0, 0
        yield rst, update, raised, spare, keep


def variants():
    base = {file: (HERE / file).read_text() for file in SOURCES}
    yield "original", base
    for case in CASES:
        name = case["name"]
        file = case["file"]
        changed = base[file]
        for old, new in case["changes"]:
            if changed.count(old) != 1:
                raise ValueError(f"{name}: not a unique replacement")
            changed = changed.replace(old, new)
        yield name, {**base, file: changed}


def text(rows):
    return "".join(json.dumps(row, separators=(",", ":")) + "\n" for row in rows)


if __name__ == "__main__":
    for key, (width, stimuli) in TESTS.items():
        (HERE / f"{key}.jsonl").write_text(text(observations(width, stimuli)))
