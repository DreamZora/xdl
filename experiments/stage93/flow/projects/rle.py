"""BufferedRle pin timing and an independent audit of the delivered frames."""
from itertools import islice

from experiments.baselines import rle


DEPTH = dict(native=3, fifo=3, sync_fifo=3,
             stored=1, registers=2, skid=1, cut_ready=2)
FIRST, TWIN, ALTERNATING, _, _, LONG = islice(rle.frames(), 6)


def vectors(kind):
    depth = DEPTH[kind]
    replace = kind not in ("skid", "cut_ready")
    rows, runs, queue = [], [], []

    def merge(byte):
        return runs and runs[-1][0] == byte and runs[-1][1] < 255 and not runs[-1][2]

    def observe(byte, ready):
        sealed = runs and (len(runs) == 2 or runs[0][1] == 255 or runs[0][2])
        space = len(queue) < depth or (replace and ready)
        visible = queue or (runs if kind == "skid" and sealed else [])
        value, size, last = visible[0] if visible else (0, 0, 0)
        return (dict(ready_in=int(len(runs) < 2 or space or merge(byte)),
                     valid_out=int(bool(visible)), data_out=value, length_out=size,
                     last_out=last), sealed and space)

    def tick(byte=None, last=0, ready=1, reset=0):
        pins = dict(rst=reset, valid_in=int(byte is not None), data_in=byte or 0,
                    last_in=last, ready_out=int(ready))
        before, move = observe(pins["data_in"], ready)
        take = pins["valid_in"] and before["ready_in"] and not reset
        if reset:
            runs.clear()
            queue.clear()
        else:
            # Enqueue before removing the delivered head: a bypass may do both.
            if move:
                queue.append(runs.pop(0))
            if ready and before["valid_out"]:
                queue.pop(0)
            if take:
                length = 1 + runs.pop()[1] if merge(byte) else 1
                runs.append((byte, length, last))
        row = dict(inputs=pins, expect=observe(pins["data_in"], ready)[0])
        if rows:
            row["before"] = before
        rows.append(row)
        return take

    def send(frames, blocked=0):
        release = len(rows) + blocked
        for frame in frames:
            for i, byte in enumerate(frame):
                while not tick(byte, int(i == len(frame) - 1), len(rows) >= release):
                    if len(rows) > release + 2:
                        raise ValueError("encoder blocked after downstream release")
        for _ in range(depth + 2):
            if not (runs or queue):
                return
            tick()
        if runs or queue:
            raise ValueError("encoder failed to drain")

    tick(reset=1)
    send([FIRST, TWIN])
    send([b"W"] * 6, blocked=10)
    tick(17, 1, ready=0)
    tick(ready=0)
    tick(18, 1, reset=1)  # Suppress both a blocked record and the next offer.
    send([b"\x11", ALTERNATING, LONG])
    return rows


def check(kind, inputs, outputs):
    """Rebuild frames solely from actual non-reset transfers, not queue state."""
    received, sent = [], []
    accepted = delivered = stalls = cancelled = blocked = 0
    first_delivery = None
    for edge, (pins, result) in enumerate(zip(inputs, outputs, strict=True), 1):
        if pins["rst"]:
            cancelled += rle.audit_epoch(received, sent, True)["discarded"]
            received.clear()
            sent.clear()
            continue
        before = result["before"]
        if pins["valid_in"]:
            if before["ready_in"]:
                received.append((edge, pins["data_in"], pins["last_in"]))
                accepted += 1
            else:
                stalls += 1
        if before["valid_out"]:
            item = rle.output(before)
            if pins["ready_out"]:
                sent.append((edge, item))
                delivered += 1
                first_delivery = first_delivery or edge
            else:
                blocked += 1
                if not result["after"]["valid_out"] or rle.output(result["after"]) != item:
                    raise ValueError(f"{kind} edge {edge}: blocked record changed")
    rle.audit_epoch(received, sent, False)
    return dict(accepted=accepted, delivered=delivered, first_delivery=first_delivery,
                stalls=stalls, output_stalls=blocked, cancelled=cancelled)
