"""Absolute transfer schedules for the single-outstanding local-to-AXI manager.

Input timing is fixed before execution. In particular a delayed AW handshake
never changes the W deadline, and vice versa. No candidate output drives a
deadline or supplies a reference value.
"""
from dataclasses import dataclass
from itertools import product

INPUTS = dict(rst=1, req_valid=1, fetch=1, write_en=1, addr=32, size_code=2,
              strb=4, req_data=32, rsp_ready=1, awready=1, wready=1,
              bvalid=1, bresp=2, arready=1, rvalid=1, rdata=32, rresp=2)
OUTPUTS = dict(req_ready=1, rsp_valid=1, rsp_error=1, rsp_data=32,
               awvalid=1, awaddr=32, awprot=3, wvalid=1, wdata=32, wstrb=4,
               bready=1, arvalid=1, araddr=32, arprot=3, rready=1)
QUIET = dict.fromkeys(OUTPUTS, 0)
IDLE = dict(QUIET, req_ready=1)


@dataclass(frozen=True)
class Request:
    addr: int
    write_en: int = 0
    size_code: int = 2
    strb: int = 15
    req_data: int = 0
    fetch: int = 0

    def legal(self):
        width = 1 << self.size_code
        lane = self.addr % 4
        if width > 4 or lane % width or self.strb != ((1 << width) - 1) << lane:
            return False
        if self.fetch and (self.write_en or width != 4):
            return False
        # AR cannot convey a byte count to a destructive word read.
        return self.write_en or width == 4 or self.addr // 4 != 0x1004 // 4


@dataclass(frozen=True)
class Plan:
    req: Request
    # Wait cycles measured from initial VALID for the request channels.
    aw: int = 0
    w: int = 0
    ar: int = 0
    delay: int = 0  # Empty cycles after the last address/data handshake.
    hold: int = 0   # Cycles of local backpressure once the reply is present.
    code: int = 0
    cancel: int = 0  # Reset edge relative to accepting the local request.


def plans(include_reserved=False):
    word = Request(0x1000, 1, req_data=0xA1B2C3D4)
    read = Request(0x1003, size_code=0, strb=8)
    byte = Request(0x1001, 1, 0, 2, 0x12345678)
    fetch = Request(0x80000000, fetch=1)
    yield Plan(word, w=7, delay=2, hold=9)
    yield Plan(read, ar=4, delay=3, hold=7)
    yield Plan(byte, aw=5, code=2)
    yield Plan(fetch, code=3)
    # This target raises both READYs together only on the cycle following
    # simultaneous presentation of AW and W. No READY is needed to launch.
    yield Plan(word, aw=1, w=1)
    yield Plan(Request(0x1008, 1, req_data=0x76543210), aw=17, w=2, code=3, hold=13)
    yield Plan(Request(0x1008), ar=17, code=2, hold=11)
    yield Plan(Request(0, fetch=1))
    yield Plan(Request(0xFFFFFFFC, fetch=1), ar=1)
    yield Plan(Request(0xFFFFFFFF, 1, 0, 8, 0xFF000000))
    yield Plan(Request(0xFFFFFFFE, size_code=1, strb=12))
    yield Plan(Request(0, 1, fetch=1), hold=2)
    yield Plan(Request(0, size_code=0, strb=1, fetch=1), hold=3)
    yield Plan(Request(2, size_code=1, strb=12, fetch=1))
    # Interrupt both request directions, split writes in either order,
    # the response wait and even apparent handshakes on the reset edge.
    yield Plan(word, aw=4, w=4, cancel=3)
    yield Plan(word, w=6, cancel=4)
    yield Plan(byte, aw=5, cancel=6)
    yield Plan(word, delay=5, cancel=3)
    yield Plan(byte, hold=4, cancel=6)
    yield Plan(read, ar=5, cancel=4)
    yield Plan(fetch, delay=4, cancel=3)
    yield Plan(read, hold=3, cancel=5)
    yield Plan(Request(0x1004, size_code=1, strb=3), hold=3, cancel=4)
    # Exhaust the width, lane and mask combinations over both MMIO words.
    for addr, size, mask, wr in product(range(0x1000, 0x1008), range(4), range(16), (0, 1)):
        payload = (addr << 16) | (size << 8) | (mask * 17)
        req = Request(addr, wr, size, mask, payload)
        yield Plan(req, code=2 if wr and addr >= 0x1004 else 0)
    if include_reserved:
        # EXOKAY is not a legal Lite response. Check defensive forwarding
        # separately from transfers driven by conforming subordinates.
        yield Plan(word, code=1, hold=2)
        yield Plan(read, code=1, hold=2)


def transaction(plan, following, index):
    """Cycle 0 accepts the local request. Handshake opportunities start at 1."""
    req = plan.req
    write = req.write_en
    legal = req.legal()
    aligned = req.addr & ~3
    last = 1 + (max(plan.aw, plan.w) if write else plan.ar)
    response = last + plan.delay + 1 if legal else 1
    end = response + plan.hold
    # Vary the full response word, including ignored bytes on narrow reads
    # and poison data on errors. Invalid channels also carry nonzero noise.
    word = 0x89ABCDEF ^ (index * 0x10101)

    def status(age, pins):
        if age == 0:
            return IDLE.copy()
        if not legal:
            return dict(QUIET, rsp_valid=1, rsp_error=1)
        if age <= last:
            if not write:
                return dict(QUIET, arvalid=1, araddr=aligned, arprot=req.fetch * 4)
            aw, w = int(age <= 1 + plan.aw), int(age <= 1 + plan.w)
            return dict(QUIET, awvalid=aw, awaddr=aligned * aw,
                        wvalid=w, wdata=req.req_data * w, wstrb=req.strb * w)
        channel = "b" if write else "r"
        valid = pins[channel + "valid"]
        data = pins["rdata"] if valid and not write and plan.code == 0 else 0
        return dict(QUIET, rsp_valid=valid, rsp_error=int(valid and plan.code != 0),
                    rsp_data=data, **{channel + "ready": pins["rsp_ready"]})

    for t in range((plan.cancel or end) + 1):
        active = req if t == 0 else following
        valid = legal and t >= response
        b, r = int(valid and write), int(valid and not write)
        # Keep READY asserted after each handshake to catch duplicate sends.
        # A following local request remains on the pins until it is taken.
        pins = dict(rst=int(t != 0 and t == plan.cancel),
                    req_valid=int(active is not None), **vars(active or Request(0)),
                    rsp_ready=int(t < response or t == end),
                    awready=int(not plan.aw or t > plan.aw),
                    wready=int(not plan.w or t > plan.w),
                    arready=int(not plan.ar or t > plan.ar),
                    bvalid=b, bresp=plan.code if b else 3,
                    rvalid=r, rresp=plan.code if r else 3, rdata=word)
        before = status(t, pins)
        # Post-edge evaluation sees the *same* input levels, including
        # response READY before any change scheduled for the next cycle.
        after = IDLE.copy() if t == end or pins["rst"] else status(t + 1, pins)
        yield pins, after, before


def vectors(include_reserved=False):
    reset = dict.fromkeys(INPUTS, 0)
    yield dict(reset, rst=1), IDLE.copy(), QUIET.copy()
    schedule = list(plans(include_reserved))
    for index, plan in enumerate(schedule):
        following = schedule[index + 1].req if index + 1 < len(schedule) else None
        yield from transaction(plan, following, index)
    yield reset, IDLE.copy(), IDLE.copy()


def relocated():
    """Move the destructive word to 0x1000. The old address is now ordinary RAM."""
    idle = dict.fromkeys(INPUTS, 0)
    request = dict(idle, req_valid=1, strb=2)
    error = dict(QUIET, rsp_valid=1, rsp_error=1)
    send = dict(QUIET, arvalid=1, araddr=0x1004)
    yield dict(idle, rst=1), IDLE, QUIET
    yield dict(request, addr=0x1001), error, IDLE
    yield dict(idle, rsp_ready=1), IDLE, error
    yield dict(request, addr=0x1005), send, IDLE
    yield dict(idle, arready=1, rsp_ready=1), dict(QUIET, rready=1), send
    yield (dict(idle, rsp_ready=1, rvalid=1, rdata=0x87654321), IDLE,
           dict(QUIET, rsp_valid=1, rsp_data=0x87654321, rready=1))
