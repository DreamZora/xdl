"""Signed fixed-point MAC. Predict latency by acceptance time and queue capacity."""
from collections import deque
from random import Random

SEED = 20261229
SOURCES = ("examples/dsp/FixedPipe.xdl", "examples/mac/Mul8.xdl")
GRAPH = {"FixedPipe": {"mul": "Mul8"}, "Mul8": {}}
INPUTS = dict(rst=1, valid_in=1, seq_in=16, a=8, b=8, addend=16, ready_out=1)
OUTPUTS = dict(ready_in=1, valid_out=1, seq_out=16, y=8)
LATENCY = 3


def signed(value, width):
    sign = 1 << (width - 1)
    return (value ^ sign) - sign


def mac(pins):
    """Exact numerator with 14 fraction bits. Add before rounding."""
    return signed(pins["a"], 8) * signed(pins["b"], 8) + signed(pins["addend"], 16)


def rounded(value):
    # Work on magnitude, independently of the HDL's two's-complement slices.
    whole, remainder = divmod(abs(value), 128)
    if remainder > 64 or (remainder == 64 and whole % 2):
        whole += 1
    return -whole if value < 0 else whole


def result(pins):
    return max(-128, min(127, rounded(mac(pins)))) & 255


def directed():
    # Start with ties of both signs. Place the positive and negative saturation
    # thresholds before the randomized stimulus, including exact endpoints.
    for total in (64, 192, -64, -192, 127*128+64, -128*128-65):
        yield 1, 1, total - 1
    for q in (-129, -128, -127, -3, -2, -1, 0, 1, 2, 125, 126, 127, 128):
        for remainder in (0, 1, 63, 64, 65, 127):
            yield -3, 7, q*128 + remainder + 21
    for a in (-128, -1, 0, 1, 127):
        for b in (-128, -1, 0, 1, 127):
            for addend in (-32768, -1, 0, 1, 32767):
                yield a, b, addend


def frames():
    """Drive held valid data through each blocked edge, until transfer or reset."""
    rng = Random(SEED)
    pending = deque()
    seq = 0

    def observe(edge, ready):
        valid = bool(pending and pending[0][0] <= edge)
        return dict(ready_in=int(len(pending) < LATENCY or ready),
                    valid_out=int(valid), seq_out=pending[0][1] if valid else 0,
                    y=pending[0][2] if valid else 0)

    edge = 0

    def step(item=None, ready=1, reset=0):
        nonlocal edge, seq
        edge += 1
        a, b, addend = item or (0, 0, 0)
        pins = dict(rst=reset, valid_in=int(item is not None),
                    seq_in=seq + 1 if item is not None else 0, a=a & 255, b=b & 255,
                    addend=addend & 65535, ready_out=ready)
        before = observe(edge, ready)
        if reset:
            pending.clear()
        else:
            if before["valid_out"] and ready:
                pending.popleft()
            if item is not None and before["ready_in"]:
                seq += 1
                pending.append((edge + LATENCY, seq, result(pins)))
        after = observe(edge + 1, ready)
        return pins, after, before if edge > 1 else dict.fromkeys(OUTPUTS, 0)

    yield step(reset=1)
    for i, item in enumerate(directed()):
        if i == 3:
            # All three slots occupied. Hold the fourth input for three extra cycles.
            for _ in range(3):
                yield step(item, ready=0)
        yield step(item)
    for _ in range(LATENCY):
        yield step()

    # Reset separately at each occupancy. With three slots the head is stalled.
    for depth in range(1, LATENCY + 1):
        for _ in range(depth):
            yield step((-128, 127, 1))
        yield step(ready=0)
        yield step(reset=1)

    held = None
    for tick in range(1536):
        if tick in (200, 850, 1260):
            held = None
            yield step(reset=1)
            continue
        if held is None and rng.randrange(5):
            held = (rng.randrange(-128, 128), rng.randrange(-128, 128),
                    rng.randrange(-32768, 32768))
        row = step(held, ready=int(rng.randrange(4) != 0 and tick % 97 >= 7))
        yield row
        if row[2]["ready_in"]:
            held = None
    if held is not None:
        yield step(held)
    for _ in range(LATENCY):
        yield step()


def audit(rows):
    """Check transfers independently of how the pipeline moves between stages."""
    accepted = delivered = cancelled = stalls = refills = bubbles = peak = 0
    sat_low = sat_high = neg_half = pos_half = 0
    outstanding = deque()
    waiting = blocked = None
    for n, (pins, after, before) in enumerate(rows, 1):
        if pins["rst"]:
            # Synchronous reset cancels transfers even when the old head
            # is still visible just before the edge.
            if after != dict(ready_in=1, valid_out=0, seq_out=0, y=0):
                raise ValueError(f"{n}: pipeline not empty after reset")
            cancelled += len(outstanding)
            outstanding.clear()
            waiting = blocked = None
            continue
        request = tuple(pins[k] for k in ("seq_in", "a", "b", "addend"))
        response = before["seq_out"], before["y"]
        if waiting and (not pins["valid_in"] or request != waiting):
            raise ValueError(f"{n}: changed input under backpressure")
        if blocked and (not before["valid_out"] or response != blocked):
            raise ValueError(f"{n}: changed output under backpressure")
        receive = pins["valid_in"] and before["ready_in"]
        send = before["valid_out"] and pins["ready_out"]
        waiting = request if pins["valid_in"] and not receive else None
        blocked = response if before["valid_out"] and not send else None
        stalls += int(blocked is not None)
        bubbles += int(not pins["valid_in"])
        refills += int(receive and send)
        if send:
            if not outstanding:
                raise ValueError(f"{n}: duplicate or spurious delivery {response}")
            earliest, tag, value = outstanding.popleft()
            if n < earliest or response != (tag, value):
                raise ValueError(f"{n}: expected tag={tag} y={value} from {earliest}, got {response}")
            delivered += 1
        if receive:
            accepted += 1
            if pins["seq_in"] != accepted:
                raise ValueError(f"{n}: wrong input sequence")
            value = mac(pins)
            neg_half += int(value < 0 and value % 128 == 64)
            pos_half += int(value > 0 and value % 128 == 64)
            sat_low += int(rounded(value) < -128)
            sat_high += int(rounded(value) > 127)
            outstanding.append((n + LATENCY, accepted, result(pins)))
        peak = max(peak, len(outstanding))
    if outstanding or blocked or waiting or accepted != delivered + cancelled or peak > LATENCY:
        raise ValueError("undrained requests or invalid occupancy")
    return dict(accepted=accepted, delivered=delivered, cancelled=cancelled, max_occupancy=peak,
                simultaneous=refills, blocked_outputs=stalls, idle_inputs=bubbles,
                negative_ties=neg_half, positive_ties=pos_half, clipped_low=sat_low,
                clipped_high=sat_high, latency=LATENCY)


def suite():
    rows = list(frames())
    return rows, audit(rows)


# Each mutation changes a temporary copy of a single statement. First discrepancy
# uses 1-based sample numbers and the actual unsigned machine representation.
FAULTS = {
    "half_up": ("FixedPipe.xdl", "guard & (sticky | odd)", "guard",
                (4, "after", "y", 0, 1)),
    "high_wrap": ("FixedPipe.xdl", "rounded > 127", "rounded > 128",
                  (11, "after", "y", 127, 128)),
    "low_wrap": ("FixedPipe.xdl", "rounded < 896", "rounded < 895",
                 (12, "after", "y", 128, 127)),
    "zero_extend": ("FixedPipe.xdl", "bit_at(mul.product, 15)", "bit_at(mul.product, 15) & 0",
                    (13, "after", "y", 128, 127)),
    "early_valid": ("FixedPipe.xdl", "drive valid_out = full3", "drive valid_out = full2",
                    (3, "after", "valid_out", 0, 1)),
    "duplicate_tag": ("FixedPipe.xdl", "move2 ? tag1 : tag2", "move2 ? tag1 : tag3",
                      (8, "after", "seq_out", 2, 1)),
    "lost_hold": ("FixedPipe.xdl", "move3 ? bounded : limited", "bounded",
                  (5, "after", "y", 0, 2)),
}
