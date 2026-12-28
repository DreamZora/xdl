"""Two independent transaction sources. No compiler, packed HDL or netlist consulted."""
from pathlib import Path
from random import Random

from ..irq_scale.model import suite as irq_snapshots
from ..stage13.cases import Case
from ..video import W, H
from ..video.oracle import suite as rasters

HERE = Path(__file__).resolve().parent
TOPS = {"PatchRange": (1, 3, 9), "ClaimSet": (1, 8, 32)}


def patches(n):
    for a, b in ((255, 0), (31, 0), (32, 0), (0, 255), (255, 255), (0, 0)):
        yield [a]*(n-1)+[b]
    for frame in rasters()[1]:
        for y in range(H-2):
            for x in range(W-2):
                yield [frame[(y+dy)*W+x+dx] for dy in range(3) for dx in range(3)][:n]


def snapshots(n):
    mask = (1 << n)-1
    yield mask, mask
    yield mask, 1
    yield mask, 0
    yield 0, mask
    for index in range(n):
        yield 1 << index, mask
        yield mask, 1 << index
    rows, _ = irq_snapshots(1, quick=False)
    for _, after, _ in rows:
        yield after["pending"] & mask, after["enabled"] & mask
    rng = Random(521011+n)
    for _ in range(128):
        yield rng.getrandbits(n), rng.getrandbits(n)


def requests(top, n):
    if top == "PatchRange":
        for pixels in patches(n):
            low, high = min(pixels), max(pixels)
            status = 0 if low == high else 1 if high-low < 32 else 2
            yield int.from_bytes(bytes(pixels), "little"), (low*256+high, status)
    else:
        for pending, enabled in snapshots(n):
            choices = [i for i in range(n) if pending >> i & enabled >> i & 1]
            selected = 2**choices[0] if choices else 0
            rest = sum(2**i for i in choices[1:])
            yield (enabled << n)+pending, ((selected << n)+rest, min(len(choices), 2))


def case(top, n):
    """Every item is held up to acceptance. A reset may cancel a pending result."""
    iw, ow = (8*n, 16) if top == "PatchRange" else (2*n, 2*n)
    inputs = dict(clk=1, rst=1, src_valid=1, src_data=iw, dst_ready=1)
    outputs = dict(src_ready=1, dst_valid=1, dst_data=ow, dst_status=2)
    items = list(requests(top, n))
    queue = []
    rows = []
    counts = dict(accepted=0, delivered=0, cancelled=0, blocked=0, bubbles=0,
                  replaced=0, categories=[0]*3, requests=len(items))
    rng = Random(520000+n)
    index = 0
    pending = False

    def observe():
        data, status = queue[0] if queue else (0, 0)
        return dict(src_ready=int(not queue or ready), dst_valid=int(bool(queue)),
                    dst_data=data, dst_status=status)

    while index < len(items) or queue:
        t = len(rows)
        reset = int(t in (0, 7, 91, 132))
        ready = int(t not in (2, 3, 6, 7) if t < 12 else rng.randrange(3) > 0)
        pending |= index < len(items) and (t < 12 or rng.randrange(5) > 0)
        word = items[index][0] if pending else rng.getrandbits(iw)
        pins = dict(rst=reset, src_valid=int(pending), src_data=word, dst_ready=ready)
        before = observe()
        if reset:
            counts["cancelled"] += len(queue)
            queue.clear()
        else:
            counts["blocked"] += int(bool(queue) and not ready and pending)
            counts["bubbles"] += int(not pending)
            if queue and ready:
                counts["delivered"] += 1
                counts["replaced"] += int(pending)
                queue.pop()
            if pending and not queue:
                response = items[index][1]
                counts["categories"][response[1]] += 1
                counts["accepted"] += 1
                queue.append(response)
                pending = False
                index += 1
        rows.append((pins, observe(), before))
    return Case(top, {"N": n}, inputs, outputs, rows, ow+3), counts


def cases():
    for name, lanes in TOPS.items():
        for n in lanes:
            yield case(name, n)
