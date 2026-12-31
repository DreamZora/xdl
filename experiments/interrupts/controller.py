"""A single-context APB controller and independent source-by-source scoreboard."""
from string import Template
from types import SimpleNamespace

from ..example_history import ROOT
from ..mcu.basic import transfer

# Archived source-rewriting trials need the original priority chain.
TEMPLATE = ROOT / "examples/interrupts/ApbIrq.xdl.in"
INPUTS = dict(rst=1, psel=1, penable=1, pwrite=1, paddr=32, pwdata=32, pstrb=4, pprot=3, sources=32)
OUTPUTS = dict(pready=1, pslverr=1, prdata=32, meip=1, irq_pending=32, irq_active=32)
GRAPH = {"ApbIrq": {}}


def _mask(count):
    if type(count) is not int or not 1 <= count <= 32:
        raise ValueError("expected 1..32 external interrupt sources")
    return (1 << count) - 1


def source(count=4):
    mask = _mask(count)
    terms = [f"bit_at(winner, {i}) ? {i+1} :" for i in range(count)]
    encode = "\n                     ".join(terms + ["zeros"])
    return Template(TEMPLATE.read_text()).substitute(count=count, mask=mask, encode=encode,
                                                      edge_mask=mask & ~13, level_mask=mask & 13)


class Model:
    """Sets contain 1-based IDs. Level signals are observed without storage."""
    INPUTS = INPUTS
    OUTPUTS = OUTPUTS
    GRAPH = GRAPH

    def __init__(self, count=4):
        self.mask = _mask(count)
        self.ids = range(1, count+1)
        self.enabled = self.active = 0
        self.last = set()
        self.waiting = set()

    def _high(self, pins):
        return {i for i in self.ids if pins["sources"] & (1 << (i-1))}

    def outputs(self, pins):
        pending = self.waiting | (self._high(pins) & {1, 3, 4})
        bitmap = sum(1 << (i-1) for i in pending)
        eligible = (i for i in pending if self.enabled & (1 << (i-1)))
        offered = 0 if self.active else min(eligible, default=0)
        error = data = 0
        if pins["psel"] and pins["penable"]:
            addr = pins["paddr"]
            if pins["pwrite"]:
                completion = addr == 8 and self.active and pins["pwdata"] == self.active
                error = int(pins["pstrb"] != 15 or not (addr == 0 or completion))
            else:
                values = {0: self.enabled, 4: bitmap, 8: offered, 12: self.active}
                if pins["pstrb"] or addr not in values:
                    error = 1
                else:
                    data = values[addr]
        return dict(pready=1, pslverr=error, prdata=data, meip=int(bool(offered)),
                    irq_pending=bitmap, irq_active=self.active)

    def step(self, pins):
        before = self.outputs(pins)
        if pins["rst"]:
            self.enabled = self.active = 0
            self.last.clear()
            self.waiting.clear()
        else:
            if pins["psel"] and pins["penable"] and not before["pslverr"]:
                if pins["pwrite"]:
                    if pins["paddr"] == 0:
                        self.enabled = pins["pwdata"] & self.mask
                    else:
                        self.active = 0
                elif pins["paddr"] == 8 and before["prdata"]:
                    self.active = before["prdata"]
                    self.waiting.discard(self.active)
            high = self._high(pins) - {1, 3, 4}
            self.waiting.update(high - self.last)
            self.last = high
        return pins, self.outputs(pins), before


def _traffic(count):
    """Exercise ordered arbitration, event races and APB side effects."""
    def bus(addr, data=None, *, high=0, on_access=None, mask=None):
        setup, access = transfer(addr, data, mask)
        yield setup | dict(sources=high)
        yield access | dict(sources=high if on_access is None else on_access)

    yield dict(rst=1)
    yield dict(penable=1, pwrite=1, pstrb=15, pwdata=0xffffffff)
    yield from bus(8)  # No eligible ID.
    yield from bus(8, 0)
    yield from bus(8, 1)
    yield dict(sources=0xffffffff)  # Pulses while masked.
    yield from bus(4)
    yield from bus(8)
    yield from bus(0, 0xffffffff)
    yield from bus(0)
    yield from bus(8, high=1, mask=1)
    yield from bus(8, high=1)  # UART beats all latched edges.
    yield from bus(8, high=1)  # Cannot claim twice.
    yield from bus(12, high=1)
    for value, mask in ((0, 15), (2, 15), (0x10001, 15), (1, 1)):
        yield from bus(8, value, high=1, mask=mask)
    yield from bus(8, 1, high=1)  # Level still asserted, immediately eligible.
    yield from bus(8, high=1)
    yield from bus(8, 1)  # Level cleared by device during service.
    yield from bus(8, 1)  # Repeated completion.
    if count >= 2:
        yield from bus(8, on_access=2)  # GPIO rises as old GPIO is claimed.
        yield from bus(4, high=2)
        yield from bus(0, 0)
        yield from bus(8, 2)
        yield from bus(8)
        yield from bus(0, 2)
        yield from bus(8)
        yield dict(sources=2)  # A new edge while the old ID is active.
        yield from bus(8)
        yield dict(sources=2)  # Repeated pending edges coalesce.
        yield from bus(8, 2)
        yield from bus(8)
        yield from bus(8, 2)
        yield from bus(8)
    # Present all sources together, then retire IDs in ascending order.
    yield dict(rst=1)
    yield from bus(0, 0xffffffff)
    yield dict(sources=0xffffffff)
    for i in range(1, count+1):
        high = (0xffffffff << (i-1)) & 0xffffffff
        yield from bus(8, high=high)
        yield from bus(8, i, high=high & ~(1 << (i-1)))
    yield from bus(8)
    # Disable selection, probe unused addresses, directions and strobes.
    yield from bus(0, 0)
    for addr in (*range(16), 16, 0x1008, 0xfffffff8):
        yield from bus(addr)
        yield from bus(addr, 1)
    for mask in range(1, 16):
        yield from bus(8, high=1, mask=mask)
        yield from bus(0, 0xffffffff, mask=mask-1)
    # Cancel claim and completion respectively on synchronous reset.
    for write in (False, True):
        yield from bus(0, 0xffffffff)
        if write:
            yield from bus(8, high=1)
        setup, access = bus(8, 1 if write else None, high=0xffffffff)
        yield setup
        yield access | dict(rst=1)
        yield from bus(12)
        yield from bus(4)


def suite(count=4):
    model = Model(count)
    rows = []
    claims, completions = [], []
    protection = 0
    for i, changes in enumerate(_traffic(count)):
        pins = dict.fromkeys(INPUTS, 0) | changes
        if pins["psel"] and not pins["penable"]:
            protection = i % 8
        if pins["psel"]:
            pins["pprot"] = protection
        row = model.step(pins)
        rows.append(row)
        _, _, old = row
        if (not pins["rst"] and pins["psel"] and pins["penable"] and
                not old["pslverr"] and pins["paddr"] == 8):
            if pins["pwrite"]:
                completions.append(pins["pwdata"])
            elif old["prdata"]:
                claims.append(old["prdata"])
    return rows, dict(sources=count, claims=claims, completions=completions,
                      resets=sum(p["rst"] for p, _, _ in rows),
                      errors=sum(old["pslverr"] for p, _, old in rows if not p["rst"]))


def unit(count=4):
    _mask(count)
    return SimpleNamespace(INPUTS=INPUTS, OUTPUTS=OUTPUTS, GRAPH=GRAPH,
                           suite=lambda: suite(count))
