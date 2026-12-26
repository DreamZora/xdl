"""Drive identical byte streams. Check delivered frames independently of queue timing."""
from hashlib import sha256
import json
from random import Random

from ..baselines import rle

DEPTHS = (0, 1, 3)


def signature(items):
    return sha256(json.dumps(items, separators=(",", ":")).encode()).hexdigest()


def audit(rows, depth):
    """See only top-level pins. Count in-flight runs from byte boundaries and actual pops."""
    accepted, sent, abandoned = [], [], []
    offers, results = [], []
    prior = held_in = held_out = None
    length = pending = slots = stall_in = stall_out = active = simultaneous = 0
    peak_bytes = peak_runs = drain = max_drain = 0
    for edge, (pins, after, before) in enumerate(rows, 1):
        if pins["rst"]:
            if accepted or sent:
                abandoned.append(dict(edge=edge, **rle.audit_epoch(accepted, sent, True)))
            accepted, sent = [], []
            prior = held_in = held_out = None
            length = pending = slots = drain = 0
            offers.append(None)
            results.append(None)
            if after["valid_out"] or not after["ready_in"]:
                raise ValueError(f"edge {edge}: reset did not clear pending records")
            continue
        active += 1
        item = rle.output(before)
        byte, last = incoming = pins["data_in"], pins["last_in"]
        if held_in is not None and (not pins["valid_in"] or incoming != held_in):
            raise ValueError(f"edge {edge}: changed input during stall")
        if held_out is not None and (not before["valid_out"] or item != held_out):
            raise ValueError(f"edge {edge}: changed output during stall")
        take = pins["valid_in"] and before["ready_in"]
        give = before["valid_out"] and pins["ready_out"]
        simultaneous += int(take and give)
        held_in = incoming if pins["valid_in"] and not take else None
        held_out = item if before["valid_out"] and not give else None
        stall_in += int(held_in is not None)
        stall_out += int(held_out is not None)
        if held_out and (not after["valid_out"] or rle.output(after) != held_out):
            raise ValueError(f"edge {edge}: blocked record overwritten")
        draining = slots and prior is None and not pins["valid_in"] and pins["ready_out"]
        drain = drain + 1 if draining else 0
        max_drain = max(max_drain, drain)
        if give:
            sent.append((edge, item))
            results.append(item)
            pending -= item[1]
            slots -= 1
            if min(slots, pending) < 0:
                raise ValueError(f"edge {edge}: output without accepted data")
        if take:
            offers.append(incoming)
            accepted.append((edge, byte, last))
            if byte != prior or length == 255:
                slots += 1
                length = 0
            length += 1
            prior = None if last else byte
            pending += 1
            peak_runs = max(slots, peak_runs)
            peak_bytes = max(pending, peak_bytes)
        if slots > 2 + depth:
            raise ValueError(f"edge {edge}: exceeded run capacity")
        if drain >= 2 + depth and (slots or after["valid_out"]):
            raise ValueError(f"edge {edge}: missed drain deadline")
    end = rle.audit_epoch(accepted, sent, False)
    n = sum(v is not None for v in offers)
    m = sum(v is not None for v in results)
    discarded = sum(part["discarded"] for part in abandoned)
    if (slots or pending or held_in or held_out or rows[-1][1]["valid_out"]
            or n != discarded + sum(item[1] for item in results if item)):
        raise ValueError("incomplete delivery or reset accounting")
    return dict(edges=len(rows), active=active, bytes_in=n, runs_out=m,
                frames_in=sum(s["frames_in"] for s in abandoned) + end["frames_in"],
                frames_out=sum(s["frames_out"] for s in abandoned) + end["frames_out"],
                cancelled=abandoned, discarded_bytes=discarded, input_stalls=stall_in,
                output_stalls=stall_out, simultaneous=simultaneous, peak_runs=peak_runs,
                peak_bytes=peak_bytes, max_drain=max_drain, bytes_per_edge=n/active,
                runs_per_edge=m/active, accepted_sha256=signature(offers),
                delivered_sha256=signature(results))


def suite(depth):
    """Depth zero is the original Rle. Nonzero depths add a synchronous output queue."""
    if depth not in DEPTHS:
        raise ValueError("unsupported baseline depth")
    rows, phases, runs, sealed = [], {}, [], []

    def observe(byte, ready):
        merge = runs and runs[-1][0] == byte and runs[-1][1] < 255 and not runs[-1][2]
        closed = runs and (len(runs) == 2 or runs[0][1] == 255 or runs[0][2])
        space = ready or len(sealed) < depth
        visible = sealed if depth else runs if closed else []
        value, size, last = visible[0] if visible else (0, 0, 0)
        return dict(ready_in=int(len(runs) < 2 or space or merge),
                    valid_out=int(bool(visible)), data_out=value, length_out=size, last_out=last)

    def tick(byte=0, last=0, valid=0, ready=1, reset=0):
        pins = dict(rst=reset, valid_in=valid, data_in=byte, last_in=last, ready_out=int(ready))
        before = observe(byte, ready) if rows else dict.fromkeys(rle.OUTPUTS, 0)
        take = valid and before["ready_in"] and not reset
        if reset:
            runs.clear()
            sealed.clear()
        else:
            if ready and before["valid_out"]:
                (sealed if depth else runs).pop(0)
            if (len(sealed) < depth and runs
                    and (len(runs) == 2 or runs[0][1] == 255 or runs[0][2])):
                sealed.append(runs.pop(0))
            if take:
                count = 1
                if runs and runs[-1][0] == byte and runs[-1][1] < 255 and not runs[-1][2]:
                    count += runs.pop()[1]
                runs.append((byte, count, last))
        rows.append((pins, observe(byte, ready), before))
        return take

    def drain():
        for _ in range(depth + 2):
            if not runs and not sealed:
                break
            tick()
        if runs or sealed:
            raise ValueError("reference missed drain deadline")

    def finish(name, start):
        phases[name] = audit(rows[start:], depth)

    tick(reset=1)
    # Draw bubbles by source byte, and readiness by active time in the random block.
    gap, sink = Random(rle.SEED + 1), Random(rle.SEED + 2)
    for index, frame in enumerate(rle.frames()):
        if index in (2, 7):
            start = len(rows)
        for i, byte in enumerate(frame):
            if index >= 7 and gap.randrange(6) == 0:
                tick(byte=byte ^ 255, last=1, ready=sink.randrange(3) != 0)
            for _ in range(128):
                if index >= 7:
                    ready = sink.randrange(3) != 0
                elif index == 2:
                    ready = len(rows) - start >= 9
                else:
                    ready = index not in (0, 1, 6)
                if tick(byte, int(i+1 == len(frame)), 1, ready):
                    break
            else:
                raise ValueError(f"stalled at frame {index} byte {i}")
        if index in (2, 5, 6):
            drain()
    drain()
    finish("frames", 0)

    # Five full records still in flight at depth three, including the
    # original two slots. Shallower versions must stop input early.
    start = len(rows)
    tick(reset=1)
    for i in range(5 * 255):
        while not tick(73, int(i == 5 * 255 - 1), 1, len(rows) > start + 5 * 255):
            if len(rows) > start + 5 * 255 + 10:
                raise ValueError("saturated input timeout")
    drain()
    # Adjacent single-byte frames alone can leave the encoder before its
    # boundary is tested. First fill every output buffer with equal records.
    boundary = len(rows)
    for _ in range(6):
        while not tick(87, 1, 1, len(rows) >= boundary + 10):
            if len(rows) > boundary + 16:
                raise ValueError("frame boundary timeout")
    drain()
    finish("capacity", start)

    start = len(rows)
    tick(reset=1)
    tick(17, 1, 1, 0)
    tick(ready=0)
    tick(18, 1, 1, 1, reset=1)
    for byte in (31, 31, 32, 33):
        tick(byte, 0, 1)
    if depth:
        tick()  # Deliver the first two-byte prefix before cancelling the remainder.
    tick(ready=0)
    tick(reset=1)
    tick(33, 1, 1)
    drain()
    finish("reset", start)
    return rows, phases
