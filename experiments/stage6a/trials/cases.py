"""Independent, deterministic trial contracts and transaction-level oracles."""

from fractions import Fraction
from itertools import product
from pathlib import Path
from random import Random

HERE = Path(__file__).parent
TASKS = ("generate_blend", "generate_pairs", "diagnostic_borrow",
         "diagnostic_shift", "behavior_distance", "behavior_fork")
WIDTHS = (1, 4, 8, 65)


def _question(task):
    if task not in TASKS:
        raise ValueError(task)
    return (HERE / f"{task}.txt").read_text()


def starter(task):
    prompt_text = _question(task)
    if not task.startswith("generate_"):
        return prompt_text[prompt_text.index("module "):]
    return None


def prompt(task, feedback=""):
    brief = (HERE.parents[1] / "agent_trials" / "briefing.txt").read_text()
    hint = f"原始故障 {feedback.strip()}\n" if feedback else ""
    return brief + _question(task) + hint


def contract(task, w):
    controls = dict(clk="clock", rst="bit")
    stream = dict(**controls, valid_in="bit", data_in=w)
    if task == "generate_blend":
        return "Blend", dict(a=w, b=w, c=w), dict(y=w)
    if task == "generate_pairs":
        return ("PairSum", dict(**stream, ready_out="bit"),
                dict(ready_in="bit", valid_out="bit", sum_out=w+1))
    if task == "diagnostic_borrow":
        return "SubBorrow", dict(a=w, b=w, bin="bit"), dict(diff=w, borrow="bit")
    if task == "diagnostic_shift":
        return ("Serial", dict(**controls, enable="bit", right="bit", serial_in="bit"),
                dict(value=w, lost="bit"))
    if task == "behavior_distance":
        return "Distance", dict(a=w, b=w), dict(less="bit", distance=w)
    if task == "behavior_fork":
        return ("Fork", dict(**stream, ready_a="bit", ready_b="bit"),
                dict(ready_in="bit", valid_a="bit", data_a=w, valid_b="bit", data_b=w))
    raise ValueError(task)


def vectors(task, w):
    limit = 1 << w
    sign = limit // 2
    values = range(limit) if w <= 4 else (0, 1, 2, 3, sign-1, sign, sign+1, limit-2, limit-1)
    if task == "generate_blend":
        for a, b, c in product(values, repeat=3):
            yield dict(a=a, b=b, c=c), dict(y=round(Fraction(a+2*b+c, 4)))
    elif task == "diagnostic_borrow":
        for a, b, borrow in product(values, values, (0, 1)):
            diff = a - b - borrow
            yield dict(a=a, b=b, bin=borrow), dict(diff=diff % limit, borrow=int(diff < 0))
    elif task == "behavior_distance":
        for a, b in product(values, repeat=2):
            x, y = (v if v < sign else v-limit for v in (a, b))
            yield dict(a=a, b=b), dict(less=int(x < y), distance=abs(x-y))
    elif task == "diagnostic_shift":
        # Store bits from least significant to most significant.
        bits, lost = [0] * w, 0
        rng = Random(51)
        for i in range(4*w+64):
            rst = int(i in (0, 2*w+9))
            enable = int(i % 7 != 3)
            right = int((i // (w+4)) % 2)
            incoming = rng.randrange(2)
            if rst:
                bits, lost = [0] * w, 0
            elif enable:
                lost = bits.pop(0 if right else -1)
                bits.insert(len(bits) if right else 0, incoming)
            value = sum(v << j for j, v in enumerate(bits))
            yield dict(rst=rst, enable=enable, right=right, serial_in=incoming), dict(value=value, lost=lost)
    elif task in ("generate_pairs", "behavior_fork"):
        yield from _stream(task, w)
    else:
        raise ValueError(task)


def _stream(task, w):
    """Consume older items before enqueueing, with a stable producer on stalls."""
    rng = Random(52)
    pairs = task == "generate_pairs"
    a, b = [], []
    pending = None

    def observe(ready_a, ready_b):
        if pairs:
            valid = int(len(a) >= 2)
            free = len(a) < 3 or ready_a
            return dict(ready_in=int(free), valid_out=valid, sum_out=sum(a[:2]) if valid else 0)
        free = (not a or ready_a) and (not b or ready_b)
        return dict(ready_in=int(free), valid_a=int(bool(a)), data_a=a[0] if a else 0,
                    valid_b=int(bool(b)), data_b=b[0] if b else 0)

    # Split consumption, stall at capacity, deliver and replace, interrupt, drain.
    steps = [(1, 0, 0), (1, 0, 0), (1, 1, 0), (1, 0, 1), (1, 0, 0),
             (1, 1, 1), (1, 0, 1), (1, 1, 0), (0, 1, 1), (1, 1, 1)]
    steps += [tuple(rng.randrange(2) for _ in range(3)) for _ in range(128)]
    steps += [(0, 1, 1)] * 4
    for i, (offer, ra, rb) in enumerate(steps):
        rst = int(i in (0, 7, 65, 66))
        if pending is None and offer:
            pending = rng.getrandbits(w)
        pins = dict(rst=rst, valid_in=int(pending is not None), data_in=pending or 0)
        pins.update(dict(ready_out=ra) if pairs else dict(ready_a=ra, ready_b=rb))
        before = observe(ra, rb)
        if rst:
            a.clear()
            b.clear()
            pending = None
        else:
            if ra and len(a) >= (2 if pairs else 1):
                del a[:2 if pairs else 1]
            if rb and b:
                b.pop()
            if pending is not None and before["ready_in"]:
                a.append(pending)
                if not pairs:
                    b.append(pending)
                pending = None
        yield pins, observe(ra, rb), before
