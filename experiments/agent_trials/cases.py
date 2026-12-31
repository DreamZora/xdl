"""Independent Python oracles, with no dependency on Xumi parsing or output."""

from itertools import product
from pathlib import Path
from random import Random

from experiments.holdout import recorded

HERE = Path(__file__).parent
TASKS = ("generate", "diagnostic", "behavior")
WIDTHS = (1, 4, 8, 65)


def saved(task):
    """The three original first attempts were recorded before the rename."""
    return recorded(HERE / "answers" / f"{task}.1.xdl").decode()


def contract(task, w):
    control = dict(clk="clock", rst="bit")
    if task == "generate":
        return "Acc", dict(**control, enable="bit", x=w), dict(value=w, overflow="bit")
    if task == "diagnostic":
        return "Mean", dict(a=w, b=w), dict(y=w)
    if task == "behavior":
        return ("Slot", dict(**control, valid_in="bit", data_in=w, ready_out="bit"),
                dict(ready_in="bit", valid_out="bit", data_out=w))
    raise ValueError(task)


def vectors(task, w):
    top = 2 ** w - 1
    rng = Random(8)
    if task == "diagnostic":
        values = range(top + 1) if w <= 4 else [0, 1, top // 2, top // 2 + 1, top - 1, top]
        for a, b in product(values, repeat=2):
            yield dict(a=a, b=b), dict(y=(a + b + 1) // 2)
    elif task == "generate":
        total = 0

        def state():
            return dict(value=min(top, total), overflow=int(total > top))

        inputs = [(1, 1, top), (0, 1, top), (0, 0, 1), (0, 1, 1), (0, 1, 0),
                  (0, 0, 0), (1, 0, 1), (0, 1, 1), (0, 1, top)]
        for i in range(96):
            inputs.append((int(i % 11 == 0), rng.randrange(2), rng.getrandbits(w)))
        for rst, enable, x in inputs:
            before = state()
            total = 0 if rst else total + enable * x
            yield dict(rst=rst, enable=enable, x=x), state(), before
    elif task == "behavior":
        queue = []
        item = None
        inputs = [(1, 1, 1), (0, 1, 1), (0, 1, 1), (0, 1, 0), (0, 1, 0),
                  (0, 0, 1), (0, 0, 1), (0, 0, 1), (0, 1, 0), (1, 1, 1)]
        for i in range(96):
            inputs.append((int(i == 27), rng.randrange(2), rng.randrange(2)))
        for i, (rst, offer, ready) in enumerate(inputs + [(0, 0, 1)] * 3):
            if offer and item is None:
                item = i * 17 & top

            def state():
                return dict(ready_in=int(not queue or ready), valid_out=int(bool(queue)),
                            data_out=queue[0] if queue else 0)

            pins = dict(rst=rst, valid_in=int(item is not None), data_in=item or 0, ready_out=ready)
            before = state()
            if rst:
                queue.clear()
                item = None
            else:
                if queue and ready:
                    queue.pop()
                if item is not None and not queue:
                    queue.append(item)
                    item = None
            yield pins, state(), before
    else:
        raise ValueError(task)
