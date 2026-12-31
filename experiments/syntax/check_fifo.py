"""Score the parameterized synchronous FIFO against an independent queue."""

from collections import deque
import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from .check import simulate, synthesize
from .frontend import compile_source
from .verify_rtl import ROOT, run, target_arg, write_dut, yosys_read


DEPTHS = (1, 2, 3, 5, 8, 9)
WIDTHS = (1, 8, 17)


def vectors(width, depth):
    queue = deque()
    rng = Random(301)
    pending = None
    sequence = 1

    def outputs(ready):
        return dict(ready_in=int(len(queue) < depth or ready),
                    valid_out=int(bool(queue)), data_out=queue[0] if queue else 0,
                    used=len(queue))

    def tick(offer, ready, rst=0):
        nonlocal pending, sequence
        # Never withdraw an offer or change its payload while backpressured.
        if offer and pending is None:
            pending = sequence & ((1 << width) - 1)
            sequence += 1
        inputs = dict(rst=rst, valid_in=int(pending is not None),
                      data_in=pending if pending is not None else rng.getrandbits(width),
                      ready_out=ready)
        before = outputs(ready)
        if rst:
            queue.clear()
            pending = None
        else:
            if queue and ready:
                queue.popleft()
            if pending is not None and len(queue) < depth:
                queue.append(pending)
                pending = None
        return inputs, outputs(ready), before

    yield tick(1, 1, rst=1)
    yield tick(1, 1)  # No bypass when empty, even with a ready consumer.
    for _ in range(depth - 1):
        yield tick(1, 0)
    for _ in range(16):
        yield tick(0, 0)
    for _ in range(depth + 1):
        yield tick(0, 1)  # Exactly D departures and one attempted underflow.

    for _ in range(depth):
        yield tick(1, 0)
    for _ in range(16):
        yield tick(1, 0)  # An extra offer must not overwrite the head.
    for _ in range(4 * depth + 1):
        yield tick(1, 1)  # Full simultaneous replacement, including D=1.
    yield tick(1, 1, rst=1)
    for i in range(256):
        yield tick(rng.randrange(2), rng.randrange(2), rst=int(i in (101, 102)))
    for _ in range(depth + 2):
        yield tick(0, 1)  # Drain even if the producer had a pending word.


def structure(work, name, target="sv"):
    # Inspect memory ports before synthesis maps storage into generic cells.
    run(work, "yosys", "-q", "-p",
        f"{yosys_read(target)}; hierarchy -check -top {name}; proc; opt; "
        "memory_collect; check -assert; write_json memory.json")
    module = json.loads((work / "memory.json").read_text())["modules"][name]
    shapes = []
    for cell in module["cells"].values():
        if cell["type"] == "$mem_v2":
            size, width, reads, writes = (
                int(cell["parameters"][key], 2) for key in ("SIZE", "WIDTH", "RD_PORTS", "WR_PORTS")
            )
            shapes.append(f"{size}x{width}:{reads}R{writes}W")
    cells, dffs = synthesize(work, name, target)
    return ",".join(shapes) or "none", cells, dffs


def main(target="sv"):
    source = (ROOT / "examples/storage/fifo.xum").read_text()
    total = 0
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        print("W=8 depth memory_collect cells DFFs")
        for depth in DEPTHS:
            for width in WIDTHS:
                try:
                    design = compile_source(source, {"W": width, "D": depth})
                    write_dut(work, design.rtl(target=target), target)
                    samples = list(vectors(width, depth))
                    simulate(work, design, samples, target)
                    total += len(samples)
                    if width == 8:
                        shape, cells, dffs = structure(work, design.name, target)
                        if shape != f"{depth}x{width}:1R1W":
                            raise RuntimeError(f"unexpected storage {shape}")
                        print(f"{depth:9}", shape, cells, dffs)
                except (OSError, ValueError, RuntimeError) as exc:
                    raise SystemExit(f"Fifo W={width} D={depth}: {exc}") from exc
    print(f"Fifo: {len(DEPTHS) * len(WIDTHS)} configurations, {total} samples passed")


if __name__ == "__main__":
    main(target_arg(__doc__))
