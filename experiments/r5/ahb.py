"""Decode the blocking, successful R5.3 firmware path from sampled pins only."""
from dataclasses import dataclass

from ..interrupts import bus
from ..mcu import bridge

ROM, RAM, IO = 0x80000000, 0x80000400, 0x1000
LEAVES = ("s0_", "s1_", "s2_")


def _value(n, pins, pin, width=1):
    value = pins.get(pin)
    if type(value) is not int or not 0 <= value < (1 << width):
        raise ValueError(f"sample {n} {pin}: expected {width} known bits, got {value}")
    return value


def _expect(n, pins, **fields):
    for pin, want in fields.items():
        got = pins.get(pin)
        if type(got) is not int or got != want:
            raise ValueError(f"sample {n} {pin}: expected {want}, got {got}")


@dataclass
class _Request:
    start: int
    port: str
    op: str
    addr: int
    data: int = 0
    apb_done: int = 0
    reply: int = 0

    @property
    def write(self):
        return int(self.op == "W")

    @property
    def mask(self):
        return 15 if self.write else 0


def _address(n, pins):
    _expect(n, pins, hready=1)
    trans = _value(n, pins, "htrans", 2)
    if not trans:
        return None
    _expect(n, pins, htrans=2, hsize=2)
    addr = _value(n, pins, "haddr", 32)
    if addr % 4:
        raise ValueError(f"sample {n} haddr: unaligned word {addr:#x}")
    if ROM <= addr < ROM+1024:
        port = "s0_"
    elif RAM <= addr < RAM+1024:
        port = "s1_"
    elif IO <= addr < IO+4096:
        port = "s2_"
    else:
        raise ValueError(f"sample {n} haddr: unmapped {addr:#x}")
    fetch = port == "s0_"
    write = _value(n, pins, "hwrite")
    _expect(n, pins, hprot=2 if fetch else 3)
    if fetch:
        _expect(n, pins, hwrite=0)
    return _Request(n, port, "F" if fetch else "W" if write else "R", addr)


def _valids(n, pins, launch=None, reply=None):
    # No other target may see an offer, even if it never asserts READY.
    for port in LEAVES:
        fields = {port+ch+"valid": 0 for ch in ("ar", "aw", "w", "r", "b")}
        if launch and launch.port == port:
            if launch.write:
                fields[port+"awvalid"] = fields[port+"wvalid"] = 1
            else:
                fields[port+"arvalid"] = 1
        if reply and reply.port == port:
            fields[port+("bvalid" if reply.write else "rvalid")] = 1
        _expect(n, pins, **fields)


def _launch(n, pins, req, stores):
    port = req.port
    if req.write:
        req.data = _value(n, pins, "hwdata", 32)
        wanted = dict(awready=1, wready=1, awaddr=req.addr, awprot=0, wdata=req.data, wstrb=15)
    else:
        wanted = dict(arready=1, araddr=req.addr, arprot=4 if req.op == "F" else 0)
    _expect(n, pins, **{port+k: v for k, v in wanted.items()})
    if req.write and port == "s1_":
        stores[n] = (pins["s1_awaddr"], pins["s1_wstrb"], pins["s1_wdata"])


def _apb(n, pins, req):
    # The original AxiApb has an input slot before SETUP. ACCESS begins
    # on the next edge. Only the final ACCESS is allowed to consume data.
    if req is None or req.port != "s2_" or n < req.start+3 or req.apb_done:
        _expect(n, pins, psel=0, penable=0)
        return
    access = int(n > req.start+3)
    _expect(n, pins, psel=1, penable=access, pwrite=req.write, paddr=req.addr, pprot=0,
            pstrb=req.mask, pwdata=req.data if req.write else 0)
    if access and _value(n, pins, "pready"):
        _expect(n, pins, pslverr=0)
        if not req.write:
            req.data = _value(n, pins, "prdata", 32)
        req.apb_done = n


def _reply(n, pins, req):
    port = req.port
    if req.write:
        _expect(n, pins, **{port+"bready": 1, port+"bresp": 0})
    else:
        _expect(n, pins, **{port+"rready": 1, port+"rresp": 0})
        if port == "s2_":
            _expect(n, pins, s2_rdata=req.data)
        else:
            req.data = _value(n, pins, port+"rdata", 32)
    req.reply = n


def decode(rows):
    """Return CPU completions and actual RAM writes, indexed from reset sample 1."""
    completed, stores = {}, {}
    current = None
    direct = None
    if not rows:
        raise ValueError("empty AHB trace")
    for n, (inputs, post, pins) in enumerate(rows, 1):
        _expect(n, inputs, rst=int(n == 1))
        if n == 1:
            _valids(n, post)
            _expect(n, post, htrans=0, hresp=0, psel=0, penable=0)
            continue
        _expect(n, pins, hresp=0, hburst=0, hmastlock=0)
        _apb(n, pins, current)
        if current is None:
            _valids(n, pins)
            current = _address(n, pins)
            continue

        req = current
        _expect(n, pins, htrans=0)
        first = n == req.start+1
        reply = (n == req.apb_done+1 if req.port == "s2_" else n == req.start+2)
        _valids(n, pins, req if first else None, req if reply else None)
        if first:
            _launch(n, pins, req, stores)
        elif req.write:
            _expect(n, pins, hwdata=req.data)
        if reply:
            _reply(n, pins, req)
        if not req.reply:
            _expect(n, pins, hready=0)
            continue
        # Infer the selected build once. A later beat cannot silently
        # switch between the direct and registered return paths.
        if direct is None:
            direct = _value(n, pins, "hready")
        _expect(n, pins, hready=direct if req.reply == n else 1)
        if pins["hready"]:
            if not req.write:
                _expect(n, pins, hrdata=req.data)
            completed[n] = (req.op, req.addr, req.mask, req.data, 0)
            current = None
    if current:
        raise ValueError(f"sample {len(rows)}: unfinished transfer from sample {current.start}")
    return completed, stores


def device_audit(rows, ram):
    """Apply R6a.2 timer, GPIO, UART, source, log and guard checks on the local clock."""
    completed, stores = decode(rows)
    apb = bridge.check_apb(rows)
    events = []
    for n, (_, _, pins) in enumerate(rows[1:], 2):
        if pins["psel"] and pins["penable"] and pins["pready"]:
            write = pins["pwrite"]
            events.append((n, ("W" if write else "R", pins["paddr"], pins["pstrb"],
                               pins["pwdata" if write else "prdata"], 0)))
    transactions = list(completed.values())
    for n, (op, addr, *_) in completed.items():
        if RAM <= addr < RAM+1024 and op != "W":
            raise ValueError(f"sample {n}: unexpected RAM read in logging program")
    writes = [("W", *item, 0) for item in stores.values()]
    devices = bus._devices(rows, events, IO)
    return dict(apb=apb, devices=devices, ram_sha256=bus._ram(writes, ram, transactions),
                ports=dict(ahb=len(completed), s0=sum(t[0] == "F" for t in transactions),
                           s1=len(stores), s2=len(events)))
