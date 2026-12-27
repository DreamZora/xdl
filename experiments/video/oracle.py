"""Evaluate signed 2D kernels over the accepted raster. No packed patches or line RAM."""
from random import Random

from ..stage8b.storage.oracle import word
from . import W, H, PORTS

HORIZONTAL = ((-1, 0, 1), (-2, 0, 2), (-1, 0, 1))
VERTICAL = tuple(zip(*HORIZONTAL))


def convolve(frame, x, y):
    def dot(kernel):
        return sum(k * frame[(y+j)*W+x+i] for j, row in enumerate(kernel) for i, k in enumerate(row))
    magnitude = abs(dot(HORIZONTAL)) + abs(dot(VERTICAL))
    return dict(x=x, y=y, strength=min(255, (magnitude+2)//4),
                first=int(x == 0 and y == 0), eol=int(x == W-3),
                last_out=int(x == W-3 and y == H-3))


class Stream:
    def __init__(self):
        self.rows = []
        self.frame = []
        self.result = self.window = self.held = None

    def observe(self, ready):
        space = self.result is None or self.window is None or ready
        values = dict(ready_in=int(space), valid_out=int(self.result is not None))
        values.update(self.result or {})
        return {k: word(values.get(k, 0), (1 << width)-1) for k, width in PORTS[1].items()}

    def edge(self, pixel=None, ready=1, rst=0):
        before = self.observe(ready) if self.rows else None
        pins = dict(rst=rst, ready_out=ready, valid_in=int(pixel is not None),
                    pixel=pixel if pixel is not None else 0xa5)
        if rst:
            self.frame.clear()
            self.held = self.window = self.result = None
        else:
            if self.held is not None and pixel != self.held:
                raise ValueError("source changed a stalled pixel")
            if self.result is None or ready:
                self.result, self.window = self.window, None
            self.held = pixel
            if self.window is None and pixel is not None:
                self.held = None
                y, x = divmod(len(self.frame), W)
                self.frame.append(pixel)
                if min(x, y) >= 2:
                    self.window = convolve(self.frame, x-2, y-2)
                if len(self.frame) == W*H:
                    self.frame.clear()
        self.rows.append(dict(inputs=pins, before=before, after=self.observe(ready)))


def suite():
    source = Stream()
    source.edge(rst=1)
    rng = Random(775)
    size = W*H
    frames = [list(range(size)), [255]*size, [255 if i % W >= 3 else 0 for i in range(size)]]
    for frame in frames:
        for pixel in frame:
            while 90 <= len(source.rows)+1 <= 93:
                source.edge(pixel, ready=0)
            source.edge(pixel)
    source.edge()
    for _ in range(5):
        source.edge(ready=0)
    source.edge()
    # Cancel two full slots and an unaccepted pixel. Do not reset RAM.
    for pixel in range(18):
        source.edge(255-pixel)
    source.edge(99, ready=0)
    source.edge(99, ready=0, rst=1)
    for _ in range(7):
        frame = [rng.randrange(256) for _ in range(size)]
        frames.append(frame)
        for pixel in frame:
            while rng.randrange(4) == 0:
                source.edge(ready=int(rng.randrange(3) != 0))
            source.edge(pixel, ready=rng.randrange(2))
            while source.held is not None:
                source.edge(pixel, ready=rng.randrange(2))
    source.edge()
    source.edge()
    source.edge()
    return source.rows, frames


def coverage(rows, frames):
    expected = [convolve(frame, x, y) for frame in frames for y in range(H-2) for x in range(W-2)]
    counts = dict(inputs=0, bubbles=0, blocked=0, stalls=0, tail_stalls=0, saturated=0,
                  outputs=0, lines=0, frames=0, resets=0)
    for i, row in enumerate(rows, 1):
        pins = row["inputs"]
        if pins["rst"]:
            counts["resets"] += 1
            continue
        pre = {k: v["value"] for k, v in row["before"].items()}
        counts["inputs"] += pins["valid_in"] & pre["ready_in"]
        counts["blocked"] += pins["valid_in"] & (1-pre["ready_in"])
        counts["bubbles"] += 1-pins["valid_in"]
        if not pre["valid_out"]:
            continue
        if not pins["ready_out"]:
            counts["stalls"] += 1
            counts["tail_stalls"] += pre["last_out"]
            if any(row["after"][k] != row["before"][k] for k in pre if k != "ready_in"):
                raise ValueError(f"sample {i} output not held")
            continue
        ticket = expected[counts["outputs"]]
        if any(pre[k] != value for k, value in ticket.items()):
            raise ValueError(f"sample {i} delivery {counts['outputs']}")
        counts["outputs"] += 1
        counts["lines"] += pre["eol"]
        counts["frames"] += pre["last_out"]
        counts["saturated"] += int(pre["strength"] == 255)
    if counts["outputs"] != len(expected) or rows[-1]["after"]["valid_out"]["value"]:
        raise ValueError("did not drain every output")
    return counts
