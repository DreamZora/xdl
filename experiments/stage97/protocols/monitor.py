"""Read a complete Xumi --sim stream and check single-return AHB-Lite timing."""
import json


def trace(vectors, stream):
    """Pair --sim input lines with actual observations, never their 'expect' fields."""
    rows = []
    replies = iter(stream)
    for index, line in enumerate(vectors, 1):
        sample = json.loads(next(replies, "null"))
        if not isinstance(sample, dict) or sample.get("sample") != index:
            raise ValueError(f"sample {index}: missing or out-of-order result")
        pins = json.loads(line)["inputs"]
        before = sample.get("before")
        if not isinstance(sample.get("after"), dict) or (index > 1 and not isinstance(before, dict)):
            raise ValueError(f"sample {index}: expected synchronous trace with both phases")
        rows.append((pins, sample["after"], before))
    end = json.loads(next(replies, "null"))
    if not (rows and isinstance(end, dict) and end.get("status") == "ok"
            and end.get("samples") == len(rows) and next(replies, None) is None):
        raise ValueError("expected a complete successful simulation")
    return rows


def check_ahb(rows):
    """Track IDLE/NONSEQ ownership, waits and two-beat ERROR at the active edge."""
    active = ending = False
    accepted = complete = cancelled = errors = waits = resets = 0
    for index, (inputs, _, before) in enumerate(rows, 1):
        if inputs.get("rst") == 1:
            resets += 1
            cancelled += int(active)
            active = ending = False
            continue
        if not resets or inputs.get("rst") != 0 or before is None:
            raise ValueError(f"sample {index}: expected prior reset and pre-edge values")
        pins = inputs | before
        htrans, ready, error = (pins.get(p) for p in ("htrans", "hready", "hresp"))
        if htrans not in (0, 2) or ready not in (0, 1) or error not in (0, 1):
            raise ValueError(f"sample {index}: expected IDLE/NONSEQ and known HREADY, HRESP")
        if not active and (not ready or error):
            raise ValueError(f"sample {index}: wait or ERROR without a data phase")
        if ending and not (ready and error):
            raise ValueError(f"sample {index}: expected final ERROR")
        if error and ready and not ending:
            raise ValueError(f"sample {index}: missing first ERROR")
        ending = bool(error and not ready)
        if ready:
            complete += int(active)
            errors += error
            active = htrans == 2
            accepted += int(active)
        elif not error:
            waits += 1
    if not resets or active:
        raise ValueError("expected reset and a drained AHB trace")
    return dict(accepted=accepted, completed=complete, cancelled=cancelled, errors=errors, waits=waits)
