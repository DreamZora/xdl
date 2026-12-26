"""Two-run streaming baseline. Generate pin timing and audit frame semantics separately."""
from itertools import groupby
from random import Random

SOURCES = ("examples/rle/Rle.xdl",)
GRAPH = {"Rle": {}}
INPUTS = dict(rst=1, valid_in=1, data_in=8, last_in=1, ready_out=1)
OUTPUTS = dict(ready_in=1, valid_out=1, data_out=8, length_out=8, last_out=1)
SEED = 20261227
DRAIN_BOUND = 2


def records(frame, complete=True):
    """Canonical byte/count/last tuples. A partial final run is still open."""
    if not frame:
        raise ValueError("empty input frame")
    chunks = []
    for byte, group in groupby(frame):
        count = len(list(group))
        chunks.extend((byte, min(255, count-start), 0) for start in range(0, count, 255))
    if complete:
        chunks[-1] = (*chunks[-1][:2], 1)
    elif chunks[-1][1] < 255:
        chunks.pop()
    return chunks


def output(pins):
    return pins["data_out"], pins["length_out"], pins["last_out"]


def audit_epoch(accepted, sent, interrupted):
    """Reconstruct frames only from accepted transfers. Check committed prefixes on reset."""
    frames = []
    frame = bytearray()
    for _, byte, last in accepted:
        frame.append(byte)
        if last:
            frames.append(frame)
            frame = bytearray()
    if frame and not interrupted:
        raise ValueError("unfinished frame")
    expected = [run for data in frames for run in records(data)]
    if frame:
        expected += records(frame, complete=False)
    if len(sent) > len(expected) or (not interrupted and len(sent) != len(expected)):
        raise ValueError(f"wrong number of records: {len(sent)} for {len(expected)} sealed runs")
    expanded = bytearray()
    index = cursor = 0
    for n, (edge, item) in enumerate(sent):
        if item != expected[n]:
            raise ValueError(f"edge {edge}: expected {expected[n]}, got {item}")
        byte, length, last = item
        cursor += length
        # A short nonfinal record requires a later, different byte as lookahead.
        boundary = cursor - 1 if last or length == 255 else cursor
        if accepted[boundary][0] >= edge:
            raise ValueError(f"edge {edge}: record delivered before run closed")
        expanded.extend([byte]*length)
        if last:
            if expanded != frames[index]:
                raise ValueError(f"frame {index}: bytes or length changed")
            index += 1
            expanded.clear()
    if expanded:
        if not interrupted or not (frames + [frame])[index].startswith(expanded):
            raise ValueError("bad prefix at reset")
    if not interrupted and index != len(frames):
        raise ValueError("missing last record")
    return dict(frames_in=len(frames), frames_out=index, discarded=len(accepted)-cursor,
                prefix_bytes=len(expanded))


def check(rows):
    """Audit handshakes using pre-edge pins only, and verify stalls across edges."""
    accepted, sent, canceled = [], [], []
    inputs = outputs = stalls_in = stalls_out = simultaneous = cycles = 0
    complete_in = complete_out = peak_slots = peak_bytes = pending_bytes = 0
    held_in = held_out = None
    slots = size = drain = max_drain = 0
    previous = None
    for edge, (pins, after, before) in enumerate(rows, 1):
        if pins["rst"]:
            stats = audit_epoch(accepted, sent, True)
            if accepted:
                canceled.append(dict(edge=edge, **stats))
            complete_in += stats["frames_in"]
            complete_out += stats["frames_out"]
            accepted, sent = [], []
            held_in = held_out = previous = None
            slots = size = drain = pending_bytes = 0
            if after["valid_out"] or not after["ready_in"]:
                raise ValueError(f"edge {edge}: reset did not clear slots")
            continue
        cycles += 1
        incoming = pins["data_in"], pins["last_in"]
        item = output(before)
        if held_in is not None and (not pins["valid_in"] or incoming != held_in):
            raise ValueError(f"edge {edge}: producer changed blocked byte")
        if held_out is not None and (not before["valid_out"] or item != held_out):
            raise ValueError(f"edge {edge}: output changed during stall")
        held_in = held_out = None
        take = pins["valid_in"] and before["ready_in"]
        give = before["valid_out"] and pins["ready_out"]
        simultaneous += int(take and give)
        if before["valid_out"]:
            if not 1 <= item[1] <= 255:
                raise ValueError(f"edge {edge}: invalid length")
            if give:
                outputs += 1
                sent.append((edge, item))
                slots -= 1
                pending_bytes -= item[1]
                if slots < 0 or pending_bytes < 0:
                    raise ValueError(f"edge {edge}: delivery without input")
            else:
                held_out = item
                stalls_out += 1
                if not after["valid_out"] or output(after) != item:
                    raise ValueError(f"edge {edge}: stalled output overwritten")
        if take:
            byte, last = incoming
            accepted.append((edge, byte, last))
            inputs += 1
            pending_bytes += 1
            if previous != byte or size == 255:
                slots += 1
                size = 0
            size += 1
            previous = None if last else byte
            peak_bytes, peak_slots = max(peak_bytes, pending_bytes), max(peak_slots, slots)
            if slots > 2:
                raise ValueError(f"edge {edge}: exceeded run capacity")
        elif pins["valid_in"]:
            held_in = incoming
            stalls_in += 1
        # Once all bytes of the frame are accepted, two consecutive ready
        # cycles without a new input must empty both slots.
        if not pins["valid_in"] and pins["ready_out"] and previous is None and (slots or give):
            drain += 1
            max_drain = max(max_drain, drain)
            if drain >= DRAIN_BOUND and (slots or after["valid_out"]):
                raise ValueError(f"edge {edge}: drain deadline exceeded")
        else:
            drain = 0
    end = audit_epoch(accepted, sent, False)
    if slots or held_in or held_out or rows[-1][1]["valid_out"]:
        raise ValueError("trace ended with pending data")
    if inputs != sum(item["discarded"] for item in canceled) + sum(
            before["length_out"] for p, _, before in rows
            if not p["rst"] and before["valid_out"] and p["ready_out"]):
        raise ValueError("cross-reset byte count mismatch")
    return dict(active_cycles=cycles, bytes_in=inputs, runs_out=outputs, simultaneous=simultaneous,
                frames_in=complete_in+end["frames_in"], frames_out=complete_out+end["frames_out"],
                input_per_cycle=inputs/cycles, output_per_cycle=outputs/cycles,
                input_stalls=stalls_in, output_stalls=stalls_out, peak_bytes=peak_bytes,
                peak_runs=peak_slots, max_drain=max_drain, interruptions=canceled)


def frames():
    """Fixed transfer stream, reusable for later buffered implementations."""
    yield bytes([0x80])
    yield bytes([0x80])
    yield bytes([0xff, 0])*9
    for n in (254, 255, 256, 510):
        yield bytes([42])*n
    rng = Random(SEED)
    for _ in range(24):
        yield b"".join(bytes([rng.randrange(256)]) * rng.randint(1, 14)
                       for _ in range(rng.randint(1, 14)))


def suite():
    """Predict pins with a queue of runs, independently audited by groupby above."""
    pending, rows = [], []

    def observe(byte, ready):
        merge = pending and pending[-1][0] == byte and pending[-1][1] < 255 and not pending[-1][2]
        visible = pending and (len(pending) > 1 or pending[0][1] == 255 or pending[0][2])
        value, size, last = pending[0] if visible else (0, 0, 0)
        return dict(ready_in=int(len(pending) < 2 or ready or merge), valid_out=int(bool(visible)),
                    data_out=value, length_out=size, last_out=last)

    def tick(byte=0, last=0, valid=0, ready=1, reset=0):
        pins = dict(rst=reset, valid_in=valid, data_in=byte, last_in=last, ready_out=ready)
        before = observe(byte, ready) if rows else dict.fromkeys(OUTPUTS, 0)
        take = valid and before["ready_in"] and not reset
        if reset:
            pending.clear()
        elif ready and before["valid_out"]:
            pending.pop(0)
        if take:
            count = 1
            if pending and pending[-1][0] == byte and pending[-1][1] < 255 and not pending[-1][2]:
                count += pending.pop()[1]
            pending.append((byte, count, last))
        rows.append((pins, observe(byte, ready), before))
        return take

    def drain():
        for _ in range(DRAIN_BOUND):
            tick()
        if pending:
            raise ValueError("driver failed to drain")

    tick(reset=1)
    rng = Random(SEED + 1)
    for index, frame in enumerate(frames()):
        for i, byte in enumerate(frame):
            if index >= 7 and rng.randrange(6) == 0:
                tick(byte=byte ^ 255, last=1, ready=rng.randrange(2))
            for retry in range(16):
                if index < 2 or index == 6:
                    ready = 0
                elif index < 7:
                    ready = int(index != 2 or retry > 0)
                else:
                    ready = int(retry == 15 or rng.randrange(3) != 0)
                if tick(byte, int(i == len(frame)-1), 1, ready):
                    break
            else:
                raise ValueError(f"frame {index} byte {i}: producer timed out")
        if index in (2, 5, 6):
            drain()
    drain()

    # Cancel a blocked final record, then a partial frame after its first
    # record crossed the output. Simultaneous reset and ready cancel the transfer.
    tick(17, 1, 1, 0)
    tick(ready=0)
    tick(18, 1, 1, 1, reset=1)
    for byte in (31, 31, 32, 33):
        tick(byte, 0, 1)
    tick(ready=0)
    tick(reset=1)
    tick(33, 1, 1)
    drain()
    return rows, check(rows)


# The first mismatching pin is in declaration order. The two adjacent
# one-byte frames at the start both contain 0x80, so a duplicate can hide.
FAULTS = {
    "drop_last": ("Rle.xdl", "let take = valid_in & ready", "let take = valid_in & ready & !last_in",
                  (2, "after", "valid_out", 1, 0)),
    "duplicate": ("Rle.xdl", "sealed & ready_out", "sealed & ready_out & !head_last",
                  (7, "after", "data_out", 255, 128)),
    "wrap": ("Rle.xdl", "(count0 != 255)", "(count0 != 0)",
             (1064, "after", "valid_out", 1, 0)),
    "merge_frames": ("Rle.xdl", "!keep_tail & !last0 &", "!keep_tail &",
                     (3, "after", "ready_in", 0, 1)),
    "lost_stalled_flag": ("Rle.xdl", "drive last_out = head_last", "drive last_out = head_last & ready_out",
                          (2, "after", "last_out", 1, 0)),
}
