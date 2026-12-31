"""Independent transaction schedules. Neither compiler nor hardware sees expectations."""
from dataclasses import dataclass
from pathlib import Path
from random import Random

from ...example_history import ROOT as FIXTURE
from ...stage8b.storage.oracle import word

ROOT = Path(__file__).resolve().parents[3]
TMP = ROOT / "target/n5"


@dataclass(frozen=True)
class Case:
    top: str
    width: int = 0
    depth: int = 0
    mode: str = "read_old"

    @property
    def name(self):
        return self.top

    @property
    def ports(self):
        if self.width:
            addr = (self.depth - 1).bit_length()
            return dict(rst=1, ra=addr, re=1, wa=addr, we=1, di=self.width), dict(dout=self.width)
        return (dict(rst_n=1, load=1, start=14, base=5, span=5, valid=1, available=8, required=8,
                     channel_end=1, group_end=1), dict(fetch=1, address=14))

    @property
    def source(self):
        return (FIXTURE / "examples/n5" / (self.top + ".xdl")).read_text()


CASES = (Case("N5Bank", 64, 256), Case("N5Partial", 272, 16), Case("N5Cursor"))
CURSOR_FAULTS = {
    "equal": ("available < required", "available <= required", (3, "before", "fetch", 0, 1)),
    "wrap": ("increment == limit ? 0 : increment", "increment",
             (7, "after", "address", 2048, 2560)),
    "group": ("channel_end & !group_end", "channel_end", (9, "after", "address", 2559, 2558)),
}


def patterns(width):
    return (1 << (width - 1)) | 0xa5, ((1 << width) - 1) ^ 0x35


def mutations(case):
    if not case.width:
        return CURSOR_FAULTS
    return {"forward": ("read_old", "read_new", (3, "after", "dout", *patterns(case.width)))}


def cursor():
    """Address in 512-entry banks. A channel restart revisits this group's origin."""
    current = origin = 0

    def step(rst_n=1, load=0, start=0, base=4, span=1, valid=1, available=0, required=8,
             channel_end=0, group_end=0):
        nonlocal current, origin
        pins = dict(rst_n=rst_n, load=load, start=start, base=base, span=span, valid=valid,
                    available=available, required=required, channel_end=channel_end,
                    group_end=group_end)
        demand = int(valid and required > available)

        def output():
            return dict(fetch=word(demand, 1), address=word((base*512 + current) % 16384, 16383))

        if not rst_n:
            current = origin = 0
        before = output()
        if rst_n:
            if load:
                current = origin = start
            elif valid:
                if channel_end and not group_end:
                    current = origin
                elif demand:
                    current = (current + 1) % (span * 512)
                if group_end:
                    origin = current
        return dict(inputs=pins, before=before, after=output())

    yield step(rst_n=0, load=1, start=91)
    yield step(load=1, start=510)
    yield step(available=8)
    yield step(available=9)
    yield step(valid=0, channel_end=1)
    yield step()
    yield step()
    yield step(channel_end=1)
    yield step(channel_end=1, group_end=1)
    yield step(available=8, channel_end=1)
    yield step()
    yield step(channel_end=1, available=8)
    yield step(rst_n=0, load=1, start=41)
    yield step(rst_n=0, valid=0)
    yield step(load=1, start=1535, base=11, span=3)
    for i in range(1540):
        yield step(base=11, span=3, required=255, available=254)
    yield step(base=11, span=3, channel_end=1)
    yield step(base=11, span=3, group_end=1, available=8)


def memory(case):
    mask = (1 << case.width) - 1
    empty = word(0, 0)
    cells = {}
    held = empty

    def step(read=None, write=None, value=0):
        nonlocal held
        pins = dict(rst=0, ra=read or 0, re=int(read is not None),
                    wa=write or 0, we=int(write is not None), di=value)
        before = held
        if read is not None:
            held = cells.get(read, empty)
        if write is not None:
            cells[write] = word(value, mask)
        return dict(inputs=pins, before=dict(dout=before), after=dict(dout=held))

    hi = case.depth - 1
    a, b = patterns(case.width)
    yield step(hi)
    yield step(write=hi, value=a)
    yield step(hi, hi, b)
    yield step(hi)
    yield step(write=0, value=mask)
    yield step(1)
    yield step(0)
    rng = Random(0x5c0)
    for i in range(case.depth):
        yield step(write=i, value=rng.getrandbits(case.width))
    for i in reversed(range(case.depth)):
        yield step(i, i, mask ^ i)
    for i in range(case.depth):
        yield step(i, hi-i, (1 << (i % case.width)))
    for i in range(case.depth):
        yield step(i)
    yield step()
