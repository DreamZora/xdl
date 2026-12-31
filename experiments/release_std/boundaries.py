"""Check known handshakes and count loss of determinable bits separately."""
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from ..stage80direct import prepare
from . import HERE, run


def drive(args, rows, events=False):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        path = work / "input.jsonl"
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))
        raw = run([*args, "--batch-size", "7", "--events" if events else "--sim", path], work)
    steps = list(map(json.loads, raw.splitlines()))
    field = "event" if events else "sample"
    footer = steps.pop()
    count = len(rows)
    require(count and len(steps) == count and footer == {
        "status": "ok", "engine": "interpreter", field + "s": count,
        "checked": sum("expect" in r for r in rows),
    }, footer)
    for i, (r, step) in enumerate(zip(rows, steps, strict=True), 1):
        expected = {field: i, "after": r.get("expect", step["after"])}
        if not events:
            expected["before"] = r.get("before")
        require(step == expected, (i, step, expected))
    return [s["after"] for s in steps]


def masks(width):
    limit = 1 << width
    for mask in range(limit):
        for payload in range(limit):
            if payload & mask == 0:
                yield dict(inputs=dict(rst=0, clk=0, payload=payload, mask=mask))


def consensus(values):
    unique = set(values)
    return unique.pop() if len(unique) == 1 else None


def merge(compiler, root):
    rows = list(masks(3))
    for row in rows:
        pins = row["inputs"]
        choices = [(b & 1, b >> 1 & 1, b >> 2) for b in range(8)
                   if b & ~pins["mask"] == pins["payload"]]
        merged = consensus(new if sel else old for old, new, sel in choices)
        changed = consensus(int(sel and new != old) for old, new, sel in choices)
        row["expect"] = dict(merged=merged, changed=changed)
    drive([compiler, HERE / "ColdMerge.xum", "--library-root", root], rows, events=True)
    result = {"ternary": len(rows)}
    for width in (3, 65):
        cap = (1 << width) - 1
        domain = range(8) if width == 3 else (0, 1, 1 << 64, cap >> 1, cap, cap // 3, cap // 3 * 2)
        rows = []
        for old, new, mask in product(domain, repeat=3):
            value = (old & ~mask) | (new & mask)
            rows.append(dict(inputs=dict(prior=old, replacement=new, mask=mask),
                             expect=dict(merged=value, changed=int(value != old))))
        drive([compiler, root / "trial/XMaskMerge.xdl", "-P", f"W={width}"], rows)
        result[str(width)] = len(rows)
    return result


def validity(compiler, root, trial, decode):
    result = {}
    for n in range(1, 65 if decode else 17):
        width = max(1, (n - 1).bit_length())
        rows = list(masks(width))
        top = "ColdDecode" if decode else "ColdSelect"
        args = [compiler, HERE.parent / f"stage80select/{top}.xum", "--library-root", root, "-P", f"N={n}"]
        if not decode:
            args += ["-P", "W=1"]
        observed = drive(args, rows, events=True)
        args[3] = trial
        fixed = drive(args, rows, events=True)
        lost = 0
        for row, after, candidate in zip(rows, observed, fixed, strict=True):
            pins = row["inputs"]
            lo, mask = pins["payload"], pins["mask"]
            want = 1 if lo | mask < n else 0 if lo >= n else None
            require(candidate == dict(after, valid=want), (n, pins, want, after, candidate))
            if after["valid"] != want:
                require(mask and after["valid"] is None and want is not None, (n, pins, want, after))
                lost += 1
            if not decode:
                require(after["data_out"] == 0, (n, pins, after))
            elif not mask:
                require(after["one_hot"] == (1 << lo if want else 0), (n, pins, after))
        result[str(n)] = dict(events=len(rows), lost=lost)
    return result


def handshakes(capacity, width):
    """Enumerate every four-edge control pattern. Keep stalled data until accepted or reset."""
    rows = []
    for controls in product(range(4), repeat=4):
        fifo = []
        last = 0
        pending = None
        for i, action in enumerate((4, *controls, 4)):
            reset = int(action == 4)
            ready = action & 1
            valid = int(not reset and (action >= 2 or pending is not None))
            value = pending if pending is not None else ((1 << width) - 1 if i % 2 else 0)

            def outputs():
                return dict(ready_in=int(len(fifo) < capacity or (capacity == 1 and ready)),
                            valid_out=int(bool(fifo)),
                            data_out=fifo[0] if fifo else last if capacity == 1 else 0)

            before = outputs()
            if reset:
                fifo.clear()
                pending, last = None, 0
            else:
                if fifo and ready:
                    fifo.pop(0)
                if valid and before["ready_in"]:
                    fifo.append(value)
                    pending, last = None, value
                elif valid:
                    pending = value
            row = dict(inputs=dict(rst=reset, valid_in=valid, ready_out=ready, data_in=value),
                       expect=outputs())
            if rows:
                row["before"] = before
            rows.append(row)
    return rows


def check(compiler, root):
    results = {"merge": merge(compiler, root)}
    for cap, path in [(1, "trial/XStored.xdl"), (2, "std/XCutReady.xdl")]:
        sizes = {}
        for width in (*range(1, 17), 65):
            rows = handshakes(cap, width)
            drive([compiler, root / path, "-P", f"W={width}"], rows)
            sizes[str(width)] = len(rows)
        results[Path(path).stem] = sizes
    with TemporaryDirectory() as tmp:
        trial = Path(tmp) / "trial"
        prepare(root, trial)
        for decode in (False, True):
            name = "XOneHotDecode" if decode else "XMux"
            results[name] = validity(compiler, root, trial, decode)
    return results
