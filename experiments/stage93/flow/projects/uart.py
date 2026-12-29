"""Predict the wire using complete frame intervals, then decode the observed line."""
from collections import deque

from experiments.stage7c.oracle import WORDS


DIV = 3
DEPTH = dict(registers=2, native=2, trial=2, fifo=2, sync_fifo=2,
             stored=1, skid=1, cut_ready=2)


def vectors(kind):
    rows = []
    waiting, wire = deque(), deque()
    replace = kind not in ("skid", "cut_ready")

    def pins():
        # At the end of the last stop interval the transmitter is free.
        ready = len(waiting) < DEPTH[kind] or (replace and len(wire) <= 1)
        return dict(ready_in=int(ready), tx=wire[0] if wire else 1)

    def tick(byte=None, reset=0):
        before = pins()
        take = not reset and byte is not None and before["ready_in"]
        if reset:
            waiting.clear()
            wire.clear()
        else:
            if wire:
                wire.popleft()
            if take and kind == "skid":
                waiting.append(byte)
            if not wire and waiting:
                value = waiting.popleft()
                bits = [0, *((value >> i) & 1 for i in range(8)), 1]
                wire.extend(bit for bit in bits for _ in range(DIV))
            if take and kind != "skid":
                waiting.append(byte)
        inputs = dict(rst=reset, valid_in=int(byte is not None), data_in=byte or 0)
        row = dict(inputs=inputs, expect=pins())
        if rows:
            row["before"] = before
        rows.append(row)
        return take

    def send(words):
        remaining = deque(words)
        for _ in range(10 * DIV * len(words) + 2):
            if tick(remaining[0] if remaining else None):
                remaining.popleft()
            if not (remaining or waiting or wire):
                return
        raise ValueError(f"{kind} transmitter failed to drain")

    tick(reset=1)
    send(WORDS)
    tick(0x13)
    tick(0x42)
    for _ in range(10):
        tick()
    tick(0x99, reset=1)  # One frame on the wire, one waiting and a competing offer.
    send([0x42, 0xC7])
    return rows


def check(kind, inputs, outputs):
    """Decode 8N1 from the pre-edge line, independent of the launch schedule."""
    pending, frame, sent, accepted = deque(), [], [], []
    stalls = cancelled = 0
    first_start = first_delivery = None
    for edge, (pins, result) in enumerate(zip(inputs, outputs, strict=True), 1):
        if pins["rst"]:
            cancelled += len(pending)
            pending.clear()
            frame.clear()
            continue
        line = result["before"]["tx"]
        if frame or not line:
            first_start = first_start or edge - 1
            frame.append(line)
            if len(frame) == 10 * DIV:
                bits = frame[::DIV]
                if bits[0] or not bits[-1] or frame != [b for b in bits for _ in range(DIV)]:
                    raise ValueError(f"{kind} edge {edge}: invalid 8N1 timing")
                value = sum(b << i for i, b in enumerate(bits[1:9]))
                if not pending or pending.popleft() != value:
                    raise ValueError(f"{kind} edge {edge}: unexpected byte {value}")
                sent.append(value)
                first_delivery = first_delivery or edge
                frame.clear()
        if pins["valid_in"]:
            if result["before"]["ready_in"]:
                accepted.append(edge)
                pending.append(pins["data_in"])
            else:
                stalls += 1
    if frame or pending or sent != [*WORDS, 0x42, 0xC7] or cancelled != 2:
        raise ValueError(f"{kind}: incomplete delivery or reset")
    return dict(accepted=len(accepted), acceptance_edges=accepted, stalls=stalls,
                first_start=first_start, first_delivery=first_delivery,
                delivered=len(sent), cancelled=cancelled)
