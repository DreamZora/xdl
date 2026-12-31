"""Explain the price of immediately hiding data on reset without editing submissions."""
from experiments.holdout import submitted
import argparse
from itertools import product
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from experiments.stage5.runner import edit
from experiments.stage78lang.replay import compare, require, word
from experiments.stage92.delay import Case
from experiments.stage92.delay.__main__ import hardware, interpreted

HERE = Path(__file__).resolve().parent
SUBMISSIONS = HERE.parent / "stage108hold"


def stimuli(top, width):
    """Exercise every offer, enable and acknowledgement mask in a fresh transaction."""
    cal = top == "calibrate"
    inputs = dict(clk=1, rst=1, active=1, offered=1, take=2)
    inputs.update(dict(gain=width, revision=3) if cal else dict(token=width, enabled=2))
    lhs, rhs = ("meter", "audit") if cal else ("first", "second")
    bits = width + 3 if cal else width
    outputs = {"room": 1, "visible": 2, lhs: bits, rhs: bits}
    rows = []
    owed = [None, None]

    def step(reset, offer, enable, take, value):
        gain, tag = value % (1 << width), value % 8
        payloads = ((tag << width) | gain, (gain << 3) | tag) if cal else (gain, gain)
        pins = dict(rst=reset, active=1-reset, offered=offer, take=take)
        pins.update(dict(gain=gain, revision=tag) if cal else dict(token=gain, enabled=enable))
        for clk in (0, 1):
            shown = sum(1 << i for i in range(2) if owed[i] is not None and enable & (1 << i))
            if reset:
                shown = 0
            ready = not reset and all(x is None or (take & shown & (1 << i))
                                      for i, x in enumerate(owed))
            actual = {"room": int(ready), "visible": shown,
                      lhs: owed[0] if shown & 1 else 0, rhs: owed[1] if shown & 2 else 0}
            rows.append((dict(clk=clk, **pins), {k: word(actual[k], w) for k, w in outputs.items()}))
            if clk == 0:
                for i in range(2):
                    if reset or take & shown & (1 << i):
                        owed[i] = None
                    if ready and offer:
                        owed[i] = payloads[i]

    for offer, enable, take in product(range(2), [3] if cal else range(4), range(4)):
        step(1, 1, 3, 3, 0)
        step(0, 1, 3, 0, 87)
        step(0, offer, enable, take, 12)
        step(0, offer, enable, 3 - take, 12)
    step(1, 0, 0, 0, 0)
    return inputs, outputs, rows


def source(top, mode):
    # Control: gate outputs with one combined predicate rather than gating
    # inside the leaf and then masking again at the application boundary.
    library = mode != "direct"
    if top == "dispatch":
        arm = "library" if library else "plain"
        return (submitted(SUBMISSIONS / "answers") / arm / "dispatch.xum").read_text()
    arm = "library" if library else "direct"
    text = (SUBMISSIONS / "calibration" / f"{arm}.xum").read_text()
    if mode != "direct" and mode != "submitted":
        for index, name in enumerate(("meter", "audit")):
            text = edit(text, f"drive {name} = active ?",
                        f"drive {name} = active & bit_at(fan.valid_out, {index}) ?")
    return text


def measure(exe, top, width, mode):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        candidate = source(top, mode)
        (work / f"{top}.xum").write_text(candidate)
        args = [exe, top + ".xum", "-P", f"W={width}"]
        if mode != "direct":
            args.extend(["--library-root", "lib"])
            copytree(HERE / "lib", work / "lib")
            if mode == "edge_only":
                path = work / "lib/trial/broadcast.xum"
                path.write_text(edit(path.read_text(), "bit_at(pending, i) ? saved : 0", "saved"))
        inputs, outputs, rows = stimuli(top, width)
        case = Case(mode, top, candidate, inputs, outputs, dict(W=width), rows, {}, mode != "direct")
        mismatch = compare(rows, interpreted(work, args, case))
        require(not mismatch, (top, mode, mismatch))
        return dict(cycles=len(rows)//2, costs=hardware(work, args, case))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    exe = parser.parse_args().compiler.resolve(strict=True)
    data = {}
    for top, width in (("calibrate", 7), ("dispatch", 5)):
        modes = ["direct", "submitted", "edge_only"]
        if top == "calibrate":
            modes.insert(2, "two_masks")
        data[top] = {mode: measure(exe, top, width, mode) for mode in modes}
    print(json.dumps(data, indent=2))
