"""Handwritten local requests and observations for a directly wired Xumi pair."""
from dataclasses import dataclass

INPUTS = dict(rst=1, req_valid=1, fetch=1, addr=32, write_en=1, size_code=2,
              strb=4, req_data=32, rsp_ready=1)
OUTPUTS = dict(req_ready=1, rsp_valid=1, rsp_error=1, rsp_data=32, image=32, effects=16)


@dataclass(frozen=True)
class Transfer:
    addr: int
    payload: int | None = None
    size: int = 2
    mask: int = 15
    fetch: int = 0
    # Expected observations at the local client and the device, no bus model.
    reply: int = 0
    changed_to: int | None = None
    error: int = 0
    local: bool = False
    stall: int = 0
    reset_reply: bool = False

    def pins(self):
        return dict(addr=self.addr, write_en=int(self.payload is not None), fetch=self.fetch,
                    req_data=self.payload or 0, size_code=self.size, strb=self.mask, req_valid=1)


CASES = (
    Transfer(0x1000, 0x12345678, changed_to=0x12345678, stall=3),
    Transfer(0x1001, 0x10AB9966, size=0, mask=2, changed_to=0x12349978),
    Transfer(0x1002, 0xCDEFDEAD, size=1, mask=12, changed_to=0xCDEF9978),
    Transfer(0x1001, size=0, mask=2, reply=0xCDEF9978),  # CPU selects the byte.
    Transfer(0x1005, size=0, mask=2, error=1, local=True, stall=2),
    Transfer(0x1006, size=1, mask=12, error=1, local=True),
    Transfer(0x1004, 0, error=1),
    Transfer(0x1008, error=1, stall=2),
    Transfer(0x80001000, 1, error=1),
    Transfer(0x80001000, fetch=1, error=1),
    Transfer(0x1004, reply=0xCDEF9978, changed_to=0, stall=9),
    Transfer(0x1000),
    Transfer(0x1000, 0xABCDEF01, changed_to=0xABCDEF01),
    Transfer(0x1000, reply=0xABCDEF01, stall=2, reset_reply=True),
    Transfer(0x1000),
    Transfer(0x1000, 1, changed_to=1),
    Transfer(0x1004, reply=1, changed_to=0),
)


def vectors():
    blank = dict.fromkeys(INPUTS, 0)
    empty = dict.fromkeys(OUTPUTS, 0)
    idle = dict(empty, req_ready=1)
    yield dict(blank, rst=1), idle, empty
    for i, tx in enumerate(CASES):
        following = CASES[i+1].pins() if i+1 < len(CASES) else {}
        active = dict(blank, **following)
        issue = dict(blank, **tx.pins(), rsp_ready=1)
        old = idle
        if tx.changed_to is not None:
            idle = dict(old, image=tx.changed_to, effects=old["effects"] + 1)
        reply = dict(idle, req_ready=0, rsp_valid=1, rsp_data=tx.reply, rsp_error=tx.error)
        if tx.local:
            yield issue, reply, old
        else:
            # One edge to enqueue locally, one for the on-chip device to act.
            sending = dict(old, req_ready=0)
            yield issue, sending, old
            yield active, reply, sending
        for _ in range(tx.stall):
            yield active, reply, reply
        if tx.reset_reply:
            idle = dict(empty, req_ready=1)
        yield dict(active, rst=int(tx.reset_reply), rsp_ready=1), idle, reply
    yield blank, idle, idle


def short():
    """A complete write and a read-clear with the response held two edges."""
    blank = dict.fromkeys(INPUTS, 0)
    write = dict(blank, req_valid=1, addr=0x1000, write_en=1, size_code=2, strb=15, req_data=42)
    read = dict(blank, req_valid=1, addr=0x1004, size_code=2, strb=15)
    accept = dict(blank, rsp_ready=1)
    waiting = dict.fromkeys(OUTPUTS, 0)
    full = dict(waiting, image=42, effects=1)
    cleared = dict(waiting, effects=2)
    snapshot = dict(cleared, rsp_valid=1, rsp_data=42)
    # All outputs of the wired pair depend only on state.
    old = None
    for pins, after in (
        (dict(blank, rst=1), dict(waiting, req_ready=1)),
        (write, waiting),
        (blank, dict(full, rsp_valid=1)),
        (accept, dict(full, req_ready=1)),
        (read, full),
        (blank, snapshot),
        (blank, snapshot),
        (blank, snapshot),
        (accept, dict(cleared, req_ready=1)),
    ):
        yield pins, after, old
        old = after
