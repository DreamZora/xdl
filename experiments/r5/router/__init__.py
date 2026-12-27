"""Direct single-master AHB schedules with independently scripted leaf inputs."""
from dataclasses import dataclass, replace

from ...interconnect.generate import FORWARD, REVERSE

ROM, RAM, IO = 0x80000000, 0x80000400, 0x1000
INPUTS = dict(rst=1, htrans=2, hsize=3, haddr=32, hwrite=1, hwdata=32,
              hprot=4, hburst=3, hmastlock=1)
OUTPUTS = dict(hready=1, hresp=1, hrdata=32)
for i in range(3):
    INPUTS.update({f"s{i}_{p}": width for p, width in REVERSE.items()})
    OUTPUTS.update({f"s{i}_{p}": width for p, width in FORWARD.items()})


@dataclass(frozen=True)
class Access:
    # Target supplied by the scenario, independent of the decoder implementation.
    addr: int
    target: int | None
    size: int = 2
    data: int | None = None
    prot: int = 3
    burst: int = 0
    lock: int = 0
    trans: int = 2
    address_delay: int = 0
    data_delay: int = 0
    response_delay: int = 0
    error: bool = False
    result: int = 0xC001BEEF

    @property
    def port(self):
        return f"s{self.target}_"

    @property
    def write(self):
        return self.data is not None


@dataclass(frozen=True)
class Slot:
    owner: Access | None = None
    phase: str = "idle"
    pending: tuple = ()
    offer: Access | None = None
    grants: tuple = ()
    response: bool = False
    reset: bool = False
    poison: bool = False

    def pins(self):
        pins = dict.fromkeys(INPUTS, 0)
        req = self.offer
        if req:
            pins.update(haddr=req.addr, htrans=req.trans, hsize=req.size, hwrite=int(req.write),
                        hprot=req.prot, hburst=req.burst, hmastlock=req.lock)
        else:
            pins.update(haddr=0xFFFFFFF0, hsize=7, hprot=3)
        tx = self.owner
        # Data belongs to the accepted address, never to the offered address.
        pins.update(rst=int(self.reset), hwdata=tx.data if tx and tx.write else 0xFEED1010)
        for i in range(3):
            port = f"s{i}_"
            for name in ("aw", "ar", "w"):
                pins[port+name+"ready"] = int(not tx or tx.target != i or name in self.grants)
            if self.poison and tx and tx.target != i:
                # Deliberately unsolicited. No leaf operation can consume these.
                pins.update({port+"bvalid": 1, port+"bresp": 2, port+"rvalid": 1,
                             port+"rresp": 2, port+"rdata": 0xDEADC000 + i})
        if self.response:
            prefix = tx.port + ("b" if tx.write else "r")
            pins[prefix+"valid"] = 1
            pins[prefix+"resp"] = 2 if tx.error else 0
            pins[tx.port+"rdata"] = tx.result
        return pins


def group(fast, *ops):
    """Assign each channel an acceptance edge, independent of DUT outputs."""
    yield Slot(offer=ops[0])
    for i, tx in enumerate(ops):
        nxt = ops[i+1] if i+1 < len(ops) else None
        if tx.target is None:
            yield Slot(tx, "error", offer=nxt)
        else:
            grants = ({"aw": tx.address_delay, "w": tx.data_delay} if tx.write
                      else {"ar": tx.address_delay})
            for tick in range(max(grants.values())+1):
                waiting = tuple(p for p in grants if grants[p] >= tick)
                accept = tuple(p for p in grants if grants[p] == tick)
                yield Slot(tx, "send", waiting, nxt, accept)
            for _ in range(tx.response_delay):
                yield Slot(tx, "reply", offer=nxt)
            yield Slot(tx, "reply", offer=nxt, response=True)
            if not tx.error:
                if not fast:
                    yield Slot(tx, "done", offer=nxt)
                continue
        # Withdraw the unaccepted speculation and re-offer it after ERROR.
        yield Slot(tx, "last")
        if nxt:
            yield Slot(offer=nxt)


def schedule(fast):
    yield Slot(reset=True)
    yield from group(
        fast, Access(RAM+3, 1, 0, 0x44332211, data_delay=2, response_delay=1),
        Access(ROM+1020, 0, prot=2, address_delay=1, response_delay=1, result=0x7C001073),
        Access(IO, 2, 1, 0xEEFF0011, address_delay=2, response_delay=2),
        Access(IO+4092, 2, error=True), Access(ROM, 0, data=0x98765432, error=True),
        Access(IO+8, 2, data=0, error=True, data_delay=1), Access(RAM+1020, 1),
        Access(IO+4, 2, result=0x1004), Access(IO+120, 2, result=0x1078))
    # Exercise every legal low address and both acceptance orders at both RW leaves.
    for base, target in ((RAM, 1), (IO+32, 2)):
        for size in range(3):
            for lane in range(0, 4, 1 << size):
                addr = base+lane
                datum = 0xCAFEAB00+lane
                yield from group(fast, Access(addr, target, size, datum, address_delay=1),
                                 Access(addr, target, size, result=datum, response_delay=1),
                                 Access(addr, target, size, ~datum & 0xFFFFFFFF, data_delay=1))
    yield from group(fast, Access(ROM+1023, 0, 0), Access(RAM+1023, 1, 0),
                     Access(IO+4095, 2, 0), Access(ROM, 0, prot=2))

    rejected = [Access(addr, None, 0) for addr in
                (0, IO-1, IO+4096, ROM-1, RAM+1024, 0xFFFFFFFF, 0x80001000)]
    rejected += [Access(RAM+lane, None, size, 0xAABBCCDD) for size in range(1, 8)
                 for lane in range(4) if size > 2 or lane % (1 << size)]
    rejected += [Access(IO+offset+lane, None, size) for offset in (4, 120)
                 for size in (0, 1) for lane in range(0, 4, 1 << size)]
    rejected += [Access(ROM, None, size, prot=2) for size in (0, 1)]
    rejected += [Access(ROM, None, data=0, prot=2), Access(RAM, None, lock=1)]
    rejected += [Access(RAM, None, prot=p) for p in range(16) if p not in (2, 3)]
    rejected += [Access(RAM, None, burst=b) for b in range(1, 8)]
    rejected += [Access(RAM, None, trans=t) for t in (1, 3)]
    yield from group(fast, *rejected, Access(RAM, 1, result=0x1234))

    # Unsolicited responses on BOTH inactive targets throughout one transfer.
    for tx in (Access(RAM, 1, response_delay=2, result=0xD00DFACE),
               Access(IO, 2, data=0x80808080, response_delay=2)):
        for beat in group(fast, tx):
            yield replace(beat, poison=True)
        yield Slot(reset=True)
    # Reset in the middle of a split write, before a read reply or on ERROR.
    for tx, cut in ((Access(RAM, 1, data=0x12121212, data_delay=3), 2),
                    (Access(IO, 2, response_delay=3), 2),
                    (Access(ROM, 0, data=0x22222222, error=True), 3)):
        frames = list(group(fast, tx))
        yield from frames[:cut]
        yield replace(frames[cut], reset=True)
        yield from group(fast, Access(ROM, 0, prot=2, result=0xABC00000))
    # Straddle the ROM/RAM boundary, the end of RAM and the 4 KiB IO page.
    yield from group(fast, Access(ROM+1023, None, 1, 0x40414243),
                     Access(RAM+1022, None, 2), Access(IO+4095, None, 1))
    yield Slot()


def observe(frame, pins, fast):
    """Outputs for a scheduled slot under current inputs, also after each edge."""
    tx = frame.owner
    phase = frame.phase
    out = dict.fromkeys(OUTPUTS, 0)
    if phase == "send":
        for channel in frame.pending:
            key = tx.port+channel
            out[key+"valid"] = 1
            if channel == "w":
                out[key+"data"] = pins["hwdata"]
                out[key+"strb"] = sum(1 << (byte % 4) for byte in
                                      range(tx.addr, tx.addr+(1 << tx.size)))
            else:
                out[key+"addr"] = tx.addr // 4 * 4
                out[key+"prot"] = 4 if tx.prot == 2 else 0
    elif phase == "reply":
        key = tx.port+("b" if tx.write else "r")
        out[key+"ready"] = 1
        if pins[key+"valid"]:
            if pins[key+"resp"]:
                phase = "error"
            elif fast:
                phase = "done"
    out["hready"] = int(phase in ("idle", "done", "last"))
    out["hresp"] = int(phase in ("error", "last"))
    if phase == "done" and not tx.write:
        out["hrdata"] = pins[tx.port+"rdata"] if fast else tx.result
    return out


def rows(fast):
    frames = list(schedule(fast))
    for i, frame in enumerate(frames):
        pins = frame.pins()
        nxt = frames[i+1] if i+1 < len(frames) else Slot()
        yield pins, observe(nxt, pins, fast), observe(frame, pins, fast)


VECTORS = ("577d60774e1a5b8d229ae49c90b89521091f3dc81efa363cb6d4cf6766f4ea4f",
           "0a274ce7aea3fb2529c5a40262e2f95ce4acf12e8261c313047f7ed7b1f7021a")


def first(fast):
    """1-based sample, phase, output, required value and injected value."""
    def error(n):
        # Ignoring SLVERR in the fast version also changes HREADY immediately.
        return (n, "before", "hready", 0, 1) if fast else (n, "before", "hresp", 1, 0)

    return {
        "raw_address": (2, "after", "s1_awaddr", RAM, RAM+3),
        "mask": (2, "after", "s1_wstrb", 8, 4),
        "drop_w": (3, "after", "s1_wvalid", 1, 0),
        "repeat_aw": (3, "after", "s1_awvalid", 0, 1),
        # The unaccepted ROM address also redirects a pending W, declared before AR.
        "address_on_wait": (3, "after", "s0_wvalid", 0, 1),
        "return_cycle": (7, "before", "hready", int(fast), int(not fast)),
        "miss_overlap": (7 if fast else 8, "after", "hready", 0, 1),
        "opcode": (7 if fast else 8, "after", "s0_arprot", 4, 0),
        "ignore_apb_error": error(19 if fast else 22),
        "ignore_rom_error": error(23 if fast else 26),
        "short_error": (19 if fast else 22, "after", "hresp", 1, 0),
        "io_alias": (204 if fast else 256, "after", "hresp", 1, 0),
        "misaligned": (207 if fast else 259, "after", "hresp", 1, 0),
        "oversize": (222 if fast else 274, "after", "hresp", 1, 0),
        "destructive_claim": (300 if fast else 352, "after", "hresp", 1, 0),
        "foreign_reply": (403 if fast else 457, "after", "hready", 0, 1),
    }
