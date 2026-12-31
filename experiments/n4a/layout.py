"""Byte-exact firmware data and ownership checks independent of Xumi decoding."""
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from struct import pack

from ..conv.reference import BIAS, fixtures

ROM, RAM, UART, DEVICE = 0x80000000, 0x80001000, 0x1000, 0x40000000
STRIDE = 2048
JOBS = tuple(fixtures()[:2])


@dataclass(frozen=True)
class Region:
    name: str
    start: int
    size: int

    @property
    def end(self):
        return self.start + ((self.size + 3) & ~3)


WINDOWS = (Region("ROM", ROM, 1024), Region("RAM", RAM, 4096),
           Region("UART", UART, 16), Region("CONV", DEVICE, 4096))
FIELDS = (Region("metadata", 16, 28), Region("pixels", 64, 189), Region("weights", 256, 135),
          Region("sums", 512, 700), Region("quantized", 1280, 175), Region("work", 1792, 256))
REGISTERS = (Region("control", 0, 20), Region("pixels", 256, 189), Region("weights", 512, 135),
             Region("sums", 1024, 700), Region("quantized", 2048, 700))


def check_regions(regions, capacity):
    used = 0
    for region in sorted(regions, key=lambda r: r.start):
        if region.start < 0 or region.start % 4 or region.size <= 0:
            raise ValueError(f"{region.name}: invalid alignment or size")
        if region.start < used:
            raise ValueError(f"{region.name}: address overlap at {region.start:#x}")
        if region.end > capacity:
            raise ValueError(f"{region.name}: needs {region.end} B, capacity {capacity} B")
        used = region.end


def ownership(start, last_input, last_store, done, last_read, ack, next_load):
    """Times are accepting edges, including the final result read response."""
    if not start < last_input < last_store < done <= last_read < ack < next_load:
        raise ValueError("premature completion or buffer reuse")


def validate():
    check_regions(WINDOWS, 1 << 32)
    check_regions(REGISTERS, 4096)
    check_regions([Region("exit", 0, 4)] + [
        Region(f"{job.name}.{r.name}", i * STRIDE + r.start, r.size)
        for i, job in enumerate(JOBS) for r in FIELDS], 4096)


def _image(completed):
    validate()
    data = bytearray(1 + (i*53 + i//256) % 255 for i in range(4096))
    data[:4] = pack("<I", int(completed))
    for number, job in enumerate(JOBS):
        parts = [pack("<7i", *BIAS, 3, 8), pack("<189b", *job.pixels),
                 pack("<135b", *job.weights)]
        if completed:
            parts.extend((pack("<175i", *job.sums), pack("<175b", *job.quantized)))
        for field, part in zip(FIELDS[:len(parts)], parts, strict=True):
            if len(part) != field.size:
                raise ValueError(field.name)
            start = number * STRIDE + field.start
            data[start:start + field.size] = part
    return bytes(data)


def initial():
    return _image(False)


def expected():
    return _image(True)


def report():
    before, after = initial(), expected()
    return dict(windows=list(map(asdict, WINDOWS)), stride=STRIDE,
                fields=[dict(asdict(r), aligned=r.end-r.start) for r in FIELDS],
                registers=list(map(asdict, REGISTERS)), jobs=[c.name for c in JOBS],
                minimum_tensor_bytes=sum(r.size for r in FIELDS[1:5]),
                scratch_bytes=dict(inputs=(48+34)*4, results=175*5, banks=8*2*4),
                initial_sha256=sha256(before).hexdigest(), final_sha256=sha256(after).hexdigest())


if __name__ == "__main__":
    print(json.dumps(report(), indent=2))
