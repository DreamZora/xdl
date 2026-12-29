"""Transaction-level panel model independent of the register description and generator."""
from experiments.interconnect.model import DEVICE, MASTER
from experiments.mcu import bridge
from experiments.mcu.generate import APB, REPLY

CONTROL = dict(rst=1, ready_in=1, hw_version=8, set_pending=12, set_errors=8)
RESPONSE = dict(REPLY, q_gain=12, q_pending=12, q_errors=8)


class Panel:
    def __init__(self):
        self.gain = 0x123
        self.pending = 0
        self.errors = 0

    def observe(self, pins):
        words = {0: self.gain, 4: pins["hw_version"], 8: self.pending, 12: self.errors}
        addr = pins["paddr"]
        ready = pins["psel"] & pins["penable"] & pins["ready_in"]
        allowed = addr in ((0, 8) if pins["pwrite"] else words)
        return dict(pready=ready, pslverr=int(ready and not allowed),
                    prdata=words[addr] if ready and allowed and not pins["pwrite"] else 0,
                    q_gain=self.gain, q_pending=self.pending, q_errors=self.errors)

    def advance(self, pins, old):
        if pins["rst"]:
            self.__init__()
            return
        addr = pins["paddr"]
        if old["pready"] and not old["pslverr"]:
            if pins["pwrite"]:
                # Work one byte at a time, not with a replicated RTL mask.
                for i in (0, 1):
                    if not pins["pstrb"] & (1 << i):
                        continue
                    lane = (0xff << (8 * i)) & 0xfff
                    byte = pins["pwdata"] & lane
                    if addr == 0:
                        self.gain = (self.gain & ~lane) | byte
                    else:
                        self.pending &= ~byte
            elif addr == 12:
                self.errors = 0
        self.pending |= pins["set_pending"]
        self.errors |= pins["set_errors"]


def transfers():
    # Byte offsets, optional write data, strobes and simultaneous hardware events.
    yield 12, None, 0, dict(set_errors=4)
    yield 12, None, 0, {}
    yield 12, None, 0, {}
    yield 8, 0xffffffff, 1, dict(set_pending=1)
    yield 8, None, 0, {}
    yield 8, 0xffffffff, 2, dict(set_pending=0x800)
    yield 8, None, 0, {}
    for mask in range(16):
        yield 0, 0xdeadcafe ^ (mask * 0x155), mask, {}
        yield 0, None, 0, {}
    for addr in (4, 12, 1, 16, 0xfffffffc):
        yield addr, 0xa5, 15, dict(set_errors=0x10)
        yield addr, None, 0, {}


def stimulus(axi):
    yield dict(rst=1)
    yield dict(set_pending=0xfff, set_errors=0xf5)
    for i, (addr, data, mask, events) in enumerate(transfers()):
        if axi:
            if data is None:
                yield dict(arvalid=1, araddr=addr, arprot=3)
            else:
                aw = dict(awvalid=1, awaddr=addr, awprot=5)
                w = dict(wvalid=1, wdata=data, wstrb=mask)
                if i % 3 == 0:
                    yield aw | w
                else:
                    yield aw if i % 3 == 1 else w
                    yield {}
                    yield w if i % 3 == 1 else aw
            yield {}  # Issue after the last request beat was accepted.
            setup = {}
            access = {}
        else:
            setup = dict(psel=1, paddr=addr, pwrite=int(data is not None),
                         pwdata=data or 0, pstrb=mask, pprot=i % 8)
            access = dict(setup, penable=1)
        yield dict(setup, ready_in=1)
        for _ in range(i % 4):
            yield access
        yield dict(access, ready_in=1, **events)
        if axi:
            # New events must survive even while a read-clear reply is stalled.
            yield dict(set_errors=2)
            yield {}
            yield dict(bready=1, rready=1)

    # Cancel an in-flight write on what would have been its completion edge.
    if axi:
        yield dict(awvalid=1, wvalid=1, wdata=0x321, wstrb=15)
        yield {}
        yield {}
        yield {}
        yield dict(rst=1, ready_in=1)
        # Cancel a half write, then restart with a read and a write in contention.
        yield dict(wvalid=1, wdata=0xdead, wstrb=15)
        yield dict(rst=1)
        yield dict(awvalid=1, wvalid=1, wdata=0x789, wstrb=15, arvalid=1)
        for _ in range(8):
            yield dict(ready_in=1, bready=1, rready=1)
    else:
        write = dict(psel=1, pwrite=1, pwdata=0x321, pstrb=15)
        yield write
        yield dict(write, penable=1)
        yield dict(write, penable=1, ready_in=1, rst=1)
        yield dict(psel=1)
        yield dict(psel=1, penable=1, ready_in=1)
    yield {}


def suite(axi):
    unit = Panel()
    bus = bridge.Bridge() if axi else None
    inputs = CONTROL | (MASTER if axi else APB)
    outputs = RESPONSE | (DEVICE | APB if axi else {})
    rows = []
    for n, event in enumerate(stimulus(axi)):
        pins = dict.fromkeys(inputs, 0) | event | {"hw_version": n % 256}
        request = pins | (bus.outputs() if axi else {})
        response = unit.observe(request)
        unit.advance(request, response)
        if axi:
            _, after, before = bus.step(pins | response)
        else:
            before = after = {}
        rows.append((pins, after | unit.observe(pins | after), before | response))
    return inputs, outputs, rows
