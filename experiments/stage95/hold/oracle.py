"""Expected physical hook positions and fault codes, independent of Xumi shifts."""
from itertools import product

WIDTHS = (5, 17, 67, 128)
LOOM_IN = dict(clk=1, rst=1, load=1, card=23, tooth=6, beat=1, paused=1)
LOOM_OUT = dict(preview=5, hooks=5, stroke=1, fault=1)
READER_OUT = dict(responded=1, bad_mark=1, code=5)
FAULTS = {
    "adjacent": ("let start = tooth", "let start = tooth ^ 1"),
    "zero_idle": ("next fired = enabled & legal", "next fired = enabled & (holes != 0)"),
    "no_pause": ("let enabled = beat & !paused", "let enabled = beat"),
}


def loom_inputs():
    all_up = (1 << 23) - 1
    # reset/load/new card/tooth/beat/pause. Test simultaneous read and replacement.
    yield 1, 1, all_up, 0, 1, 0
    yield 0, 1, 0x5C0021, 18, 0, 0
    yield 0, 1, 0, 18, 1, 0
    yield 0, 1, all_up, 7, 1, 0
    yield 0, 0, 0, 19, 1, 0
    yield 0, 1, 3, 0, 1, 1
    yield 0, 0, 0, 0, 1, 0
    yield 1, 1, all_up, 0, 1, 1
    for card in [0, all_up, 0x552C93, *(1 << i for i in range(23))]:
        yield 0, 1, card, 0, 0, 0
        for tooth in range(64):
            yield 0, 0, card ^ all_up, tooth, 1, 0


def loom(fault=None):
    card = hooks = stroke = missed = 0
    for cycle, values in enumerate(loom_inputs()):
        rst, load, new, tooth, beat, paused = values
        if fault == "adjacent":
            tooth ^= 1
        tracks = range(tooth, tooth + 5)
        valid = all(pin in range(23) for pin in tracks)

        def pins():
            raised = sum(2**j for j, pin in enumerate(tracks) if card & 2**pin)
            return dict(preview=raised if valid else 0, hooks=hooks, stroke=stroke, fault=missed)

        row = dict(inputs=dict(zip(list(LOOM_IN)[1:], values, strict=True)))
        if cycle:
            row["before"] = pins()
        if rst:
            card = hooks = stroke = missed = 0
        else:
            action = beat and (not paused or fault == "no_pause")
            stroke, missed = int(action and valid), int(action and not valid)
            if stroke:
                hooks = row["before"]["preview"]
                if fault == "zero_idle" and hooks == 0:
                    stroke = 0
            if load:
                card = new
        yield dict(row, expect=pins())


def reader(width):
    full = (1 << width) - 1
    alternating = sum(2**i for i in range(0, width, 2))
    patterns = ((0, 0), (0, 31), (full, 31), (alternating, 22), (full // 7, 3))
    for mark, at_end, poll in product(range(128), range(2), range(2)):
        positions = range(mark - 4, mark + 1) if at_end else range(mark, mark + 5)
        legal = all(pin in range(width) for pin in positions)
        for report, invert in patterns:
            yield reading(mark, at_end, poll, positions, legal, report, invert)
        if poll and legal:
            for pin in positions:
                yield reading(mark, at_end, poll, positions, legal, 2**pin, 0)


def reading(mark, at_end, poll, positions, legal, report, invert):
    response = int(poll and legal)
    value = 0
    if response:
        for i, pin in enumerate(positions):
            if bool(report & 2**pin) != bool(invert & 2**i):
                value += 2**i
    return dict(inputs=dict(report=report, mark=mark, at_end=at_end, poll=poll, invert=invert),
                expect=dict(responded=response, bad_mark=int(poll and not legal), code=value))
