"""Schedule complete transactions before running the DUT. No output feeds the master."""
from dataclasses import dataclass
from random import Random

from experiments.stage123.bus.oracle import Panel


INPUTS = dict(rst=1, htrans=2, hsize=3, haddr=32, hwrite=1, hwdata=32,
              hprot=4, hburst=3, hmastlock=1, ready_in=1, hw_version=8,
              set_pending=12, set_errors=8)
OUTPUTS = dict(hready=1, hresp=1, hrdata=32, psel=1, penable=1, pwrite=1,
               paddr=32, pwdata=32, pstrb=4, pprot=3, pready=1, pslverr=1,
               prdata=32, q_gain=12, q_pending=12, q_errors=8)


@dataclass(frozen=True)
class Request:
    addr: int
    data: int | None = None
    size: int = 2
    prot: int = 3
    burst: int = 0
    lock: int = 0

    @property
    def pins(self):
        return dict(htrans=2, haddr=self.addr, hwrite=int(self.data is not None),
                    hsize=self.size, hprot=self.prot, hburst=self.burst, hmastlock=self.lock)

    @property
    def lanes(self):
        if self.size > 2 or self.prot != 3 or self.burst or self.lock:
            return 0
        if self.data is None and self.size != 2:
            return 0
        size = 1 << self.size
        if self.addr % size:
            return 0
        return ((1 << size) - 1) << (self.addr % 4)

    def phases(self, wait, gain):
        if not self.lanes:
            return ['reject', 'tail']
        allowed = (gain, 8) if self.data is not None else (gain, 4, 8, 12)
        finish = ['done'] if self.addr & ~3 in allowed else ['fault', 'tail']
        return ['setup'] + ['wait'] * wait + finish


def program(gain):
    # Force a stalled write with distinguishable address-phase HWDATA, then
    # preserve a newly set bit on the same edge as a read-clear.
    yield Request(gain, 0xfee)
    yield Request(gain)
    yield Request(12)
    yield Request(12)
    yield Request(8, 0xff, 0)
    yield Request(8)
    yield Request(9, 0xf00, 0)
    yield Request(8)
    yield Request(12, 0xffffffff)
    yield Request(4, 0x100)
    yield Request(4)
    yield Request(0 if gain else 16, 0)
    yield Request(0 if gain else 16)
    yield Request(0x80000000 + gain, 1)
    yield Request(gain + 1, 2, 1)
    yield Request(12, size=1)
    yield Request(12, prot=1)
    yield Request(gain, 7, burst=1)
    yield Request(gain, 8, lock=1)
    yield Request(gain, 9, size=3)
    rng = Random(151)
    for i in range(24):
        for addr in (gain, 8):
            yield Request(addr + i % 4, rng.getrandbits(32), 0)
            yield Request(addr + (i % 2) * 2, rng.getrandbits(32), 1)
            yield Request(addr)
        yield Request(12)
        yield Request(4 if i % 2 else 0xfffffffc)


def bus_plan(gain):
    # First cycle of the next transaction is the final data cycle of this one.
    commands = list(program(gain))
    yield dict(rst=1), None, 'idle'
    yield commands[0].pins | dict(hwdata=0x55, set_pending=0xfff, set_errors=0x44), None, 'idle'
    for i, item in enumerate(commands):
        offered = commands[i + 1].pins if i + 1 < len(commands) else {}
        data = item.data if item.data is not None else 0x12340000 + i
        for stage in item.phases((i + 2) % 5, gain):
            changes = {}
            if stage == 'done':
                if i == 2:
                    changes['set_errors'] = 0x80
                if i == 4:
                    changes['set_pending'] = 1
            if i >= 20 and stage == 'wait':
                changes = dict(set_errors=(1 << (i % 8)), set_pending=(1 << (i % 12)))
            yield offered | dict(hwdata=data, ready_in=int(stage != 'wait')) | changes, item, stage
    for item in (Request(gain, 0xabc), Request(12)):
        yield item.pins | dict(set_errors=2), None, 'idle'
        yield dict(hwdata=item.data or 0), item, 'setup'
        yield dict(hwdata=item.data or 0), item, 'wait'
        yield dict(hwdata=item.data or 0, rst=1), item, 'wait'
    yield {}, None, 'idle'


def vectors(gain):
    # The original panel oracle uses address zero for gain. Swap two windows
    # on the model side so it still rejects the old address after relocation.
    bank = Panel()
    phases = list(bus_plan(gain))
    blank = dict.fromkeys(INPUTS, 0)
    for i, (signals, item, stage) in enumerate(phases):
        pins = blank | dict(hw_version=(0x42 + i) % 256) | signals

        def observe(owner, phase):
            selected = phase in ('setup', 'wait', 'done', 'fault')
            write = selected and owner.data is not None
            address = owner.addr & ~3 if selected else 0
            command = dict(psel=int(selected), penable=int(selected and phase != 'setup'),
                           pwrite=int(write), paddr=address, pwdata=pins['hwdata'] if write else 0,
                           pstrb=owner.lanes if write else 0, pprot=int(selected))
            mapped = {gain: 0, 0: gain}.get(address, address)
            access = pins | command | dict(paddr=mapped)
            response = bank.observe(access)
            fault = response['pslverr']
            success = response['pready'] and not fault
            ahb = dict(hready=int(phase in ('idle', 'tail') or success),
                       hresp=int(phase in ('reject', 'tail') or fault),
                       hrdata=response['prdata'])
            return command | response | ahb, access

        before, commit = observe(item, stage)
        bank.advance(commit, before)
        following = phases[i + 1][1:] if i + 1 < len(phases) else (None, 'idle')
        after, _ = observe(*following)
        yield pins, after, before
