"""Independent schedule for the tiled outer product. No DUT or RTL inputs."""
from collections import deque
from dataclasses import dataclass
from random import Random
from types import SimpleNamespace

from .workloads import load


@dataclass(frozen=True)
class Shape:
    m: int
    k: int
    n: int
    banks: int
    unit: int
    cols: int
    latency: int

    @property
    def rows(self):
        return self.banks * self.unit

    @property
    def params(self):
        return dict(M=self.m, K=self.k, N=self.n, B=self.banks, U=self.unit, C=self.cols,
                    P=self.latency, X=len(range(0, self.n, self.cols)),
                    Y=len(range(0, self.m, self.rows)))

    @property
    def depth(self):
        return self.params["Y"] * self.n

    @property
    def ports(self):
        address = (self.depth - 1).bit_length()
        inputs = dict(clk=1, rst=1, valid_in=1, ready_out=1, a_in=8*self.rows,
                      b_in=8*self.cols, scan=address)
        outputs = dict(ready_in=1, partial=32*self.rows*self.cols, valid_out=1,
                       write_addr=address, write_data=32*self.rows, last=1,
                       finished=1, read_data=32*self.rows)
        return SimpleNamespace(name="engine", inputs=inputs, outputs=outputs)


JOBS = {"narrow": Shape(11, 23, 13, 3, 2, 5, 2),
        "wide": Shape(19, 31, 17, 8, 1, 7, 4),
        "n5_narrow": Shape(84, 1375, 25, 3, 2, 5, 2),
        "n5": Shape(84, 1375, 25, 8, 1, 7, 4)}


def pack(values, width):
    mask = (1 << width) - 1
    return sum((value & mask) << (i * width) for i, value in enumerate(values))


def trace(job):
    """Schedule transactions by matrix coordinates and delay the independent sums."""
    a, b, result = load(job.m, job.k, job.n)
    height, width = job.rows, job.cols
    tiles = [(y, x) for y in range(0, job.m, height) for x in range(0, job.n, width)]
    words = [pack((result[r][c] for r in range(y, min(y + height, job.m))), 32)
             for y in range(0, job.m, height) for c in range(job.n)]
    clear = dict(ready_in=1, partial=0, valid_out=0, write_addr=0, write_data=0,
                 last=0, finished=0, read_data=0)
    cycles = []

    def tick(after, *, rst=0, valid=0, a_in=0, b_in=0, ready=0, scan=0):
        inputs = dict(rst=rst, valid_in=valid, a_in=a_in, b_in=b_in, ready_out=ready, scan=scan)
        before = cycles[-1][1] if cycles else None
        if before and before["finished"]:
            before = dict(before, read_data=words[scan])
        cycles.append((inputs, after, before))

    # Cancel a non-empty pipeline on a rising edge. This leaves previous sums
    # nonzero before reset, and pending tokens with distinct operands in flight.
    tick(clear, rst=1)
    for i in range(job.latency + 2):
        count = max(0, i + 1 - job.latency)
        tick(dict(clear, partial=count * (count + 1)), valid=1, a_in=i + 1, b_in=2)
    tick(clear, rst=1, ready=1, valid=1)
    for _ in range(job.latency + 1):
        tick(clear)

    def offer(addr, partial):
        return dict(clear, ready_in=0, partial=partial, valid_out=1, write_addr=addr,
                    write_data=words[addr], last=int(addr == len(words) - 1))

    partial = 0
    for y, x in tiles:
        start = y // height * job.n + x
        columns = min(width, job.n - x)
        prefix = [0] * (width * height)
        expected = deque([partial] * job.latency)
        for k in range(job.k):
            # Bubbles and asymmetric poison must not contribute a single term.
            if (x + 3*y + k) % 13 == 7:
                expected.append(expected[-1])
                tick(dict(clear, partial=expected.popleft()), a_in=255, b_in=127)
            left = [a[r][k] if r < job.m else -105 for r in range(y, y + height)]
            right = [b[k][c] if c < job.n else 73 for c in range(x, x + width)]
            for c in range(columns):
                for r in range(min(height, job.m - y)):
                    prefix[c * height + r] += left[r] * right[c]
            expected.append(pack(prefix, 32))
            tick(dict(clear, ready_in=int(k + 1 < job.k), partial=expected.popleft()),
                 valid=1, a_in=pack(left, 8), b_in=pack(right, 8))
        while expected:
            partial = expected.popleft()
            tick(dict(clear, ready_in=0, partial=partial) if expected else offer(start, partial))
        for addr in range(start, start + columns):
            final = addr == len(words) - 1
            for _ in range(7 if final else (addr * 3 + 1) % 4):
                tick(offer(addr, partial))
            if final:
                tick(dict(clear, partial=partial, ready_in=0, finished=1, read_data=words[0]),
                     ready=1)
            elif addr + 1 == start + columns:
                tick(dict(clear, partial=partial), ready=1)
            else:
                tick(offer(addr + 1, partial), ready=1)
    order = list(range(len(words)))
    Random(184).shuffle(order)
    for addr in order:
        tick(dict(clear, ready_in=0, partial=partial, finished=1, read_data=words[addr]),
             scan=addr, valid=1, ready=1)
    return SimpleNamespace(ports=job.ports, rows=cycles, result=result)
