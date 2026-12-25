"""Byte-oriented device specification and an absolute request/response schedule."""
from dataclasses import dataclass

BASE = 0x1000
# First mismatching post-edge sample (1-based) for each source mutation.
FAULTS = dict(wrong_payload=3, repeated_accept=4, missed_clear=22, hidden_error=33)
INPUTS = dict(rst=1, req_valid=1, addr=32, write_en=1, size_code=2,
              strb=4, wdata=32, rsp_ready=1)
OUTPUTS = dict(req_ready=1, rsp_valid=1, rsp_error=1, rdata=32, image=32, effects=16)


@dataclass(frozen=True)
class Request:
    addr: int
    write_en: int = 0
    size_code: int = 2
    strb: int = 15
    wdata: int = 0


def execute(storage, req):
    """Update a bytearray once. Return response error, data and side effect count."""
    offset = req.addr - BASE
    n = 1 << req.size_code
    if (req.addr, req.write_en, req.size_code, req.strb) == (BASE + 4, 0, 2, 15):
        value = int.from_bytes(storage, "little")
        storage[:] = bytes(4)
        return 0, value, 1
    if not (0 <= offset <= 4 - n and offset % n == 0 and req.strb == ((1 << n)-1) << offset):
        return 1, 0, 0
    region = slice(offset, offset+n)
    if req.write_en:
        storage[region] = req.wdata.to_bytes(4, "little")[region]
        return 0, 0, 1
    return 0, int.from_bytes(storage[region], "little") << (8*offset), 0


def tasks():
    # Request, stalled response cycles, abort response by synchronous reset.
    yield Request(BASE, 1, wdata=0xA1B2C3D4), 11, False
    yield Request(BASE+1, 1, 0, 2, 0x0000FF00), 0, False
    yield Request(BASE+2, 0, 1, 12), 2, False
    yield Request(BASE+4), 7, False
    yield Request(BASE), 0, False
    yield Request(BASE+4, 1, wdata=1), 4, False
    yield Request(0x80001000), 0, False
    yield Request(BASE, 1, wdata=0x12345678), 3, True
    yield Request(BASE+4), 1, True
    for addr in range(BASE, BASE+8):
        for size in range(4):
            for strobe in range(16):
                for wr in (1, 0):
                    req = Request(addr, wr, size, strobe, 0x81726354 ^ (addr * 257 + strobe))
                    yield req, (strobe + addr) % 3, False


def vectors():
    plan = list(tasks())
    storage, effects = bytearray(4), 0

    def status(reset, response=None):
        err, data = (0, 0) if reset or response is None else response
        return dict(req_ready=int(not reset and response is None),
                    rsp_valid=int(not reset and response is not None), rsp_error=err,
                    rdata=data, image=int.from_bytes(storage, "little"), effects=effects)

    def pins(req, ready, reset=0):
        return dict(rst=reset, req_valid=int(req is not None), rsp_ready=ready,
                    **vars(req or Request(0)))

    yield pins(None, 1, 1), status(True), status(True)
    yield pins(None, 1), status(False), status(False)
    for i, (req, wait, abort) in enumerate(plan):
        old = status(False)
        error, data, count = execute(storage, req)
        effects += count
        pending = status(False, (error, data))
        yield pins(req, 1), pending, old
        # The following request is offered early, with all fields fixed until accepted.
        following = plan[i+1][0] if i+1 < len(plan) else None
        for _ in range(wait):
            yield pins(following, 0), pending, pending
        if abort:
            old = status(True, (error, data))
            effects = 0
            storage[:] = bytes(4)
            yield pins(following, 1, 1), status(True), old
        else:
            yield pins(following, 1), status(False), pending
    yield pins(None, 1), status(False), status(False)
