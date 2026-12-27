"""R6c.4 pin oracle. Run the reviewed ROM against independent clocked peers."""
from struct import unpack_from

from ..axi_lite.bridge import Request
from ..interconnect.model import DEVICE, MASTER as LITE
from ..interrupts import local
from ..interrupts.core import Processor
from ..mcu.system import lines, port
from ..r6b.model import Core
from ..rv32.core.oracle import request
from . import CMD, MASTER, SLAVE, STATUS, bytespec, control, firmware
from .protocol import task
from .shared.oracle import Scoreboard

_BUS = ("req_valid", "fetch", "addr", "write_en", "size_code", "strb", "wdata", "rsp_ready")
_IDLE = dict.fromkeys(MASTER | STATUS, 0)
_BUSY = dict(_IDLE, busy=1)


class _Old(Processor):
    """Expose R6a.2 local pins before the single-outstanding AXI bridge."""

    def _transfer(self, op, addr, mask=15, data=0):
        yield request(addr, fetch=int(op == "F"), write=int(op == "W"), mask=mask,
                      value=data if op == "W" else 0)
        while True:
            pins = yield dict(rsp_ready=1)
            if pins["rsp_valid"]:
                return pins["rsp_error"], pins["rdata"]

    def outputs(self, pins=None):
        # Processor._run also reads the live CSR data at the retirement edge.
        if pins is not None:
            self.pending = pins["meip"] << 11
        raw = super().outputs()
        result = {k: raw.get(k, 0) for k in local.OUTPUTS}
        if result["interrupt"]:
            result.update(dict.fromkeys(_BUS, 0))
        return result


def _copy():
    """Issue a segment only after its predecessor's successful B handshake."""
    while True:
        pins = yield _IDLE
        if not pins["start"]:
            continue
        args = pins["src"], pins["dst"], pins["length"]
        success = False
        if bytespec.valid(*args):
            for src, dst, length in bytespec.plan(*args):
                count = (length+3)//4
                ar = dict(_BUSY, arvalid=1, araddr=src, arsize=2, arburst=1, arlen=count-1)
                while not (yield ar)["arready"]:
                    pass
                words, failed = [], False
                while len(words) < count:
                    pins = yield dict(_BUSY, rready=1)
                    if pins["rvalid"]:
                        words.append(pins["rdata"])
                        failed |= bool(pins["rresp"])
                if failed:
                    break
                aw = dict(awvalid=1, awaddr=dst, awsize=2, awburst=1, awlen=count-1)
                sent = 0
                while aw or sent < count:
                    out = _BUSY | aw
                    if sent < count:
                        mask = (1 << min(4, length-4*sent))-1
                        out.update(wvalid=1, wdata=words[sent], wstrb=mask, wlast=int(sent == count-1))
                    pins = yield out
                    if pins["awready"]:
                        aw = {}
                    if out["wvalid"] and pins["wready"]:
                        sent += 1
                while True:
                    pins = yield dict(_BUSY, bready=1)
                    if pins["bvalid"]:
                        break
                if pins["bresp"]:
                    break
            else:
                success = True
        result = dict(_IDLE, irq=1, done=int(success), error=int(not success))
        while not (yield result)["ack"]:
            pass


class _Board:
    def __init__(self, core, profile):
        if core not in ("pipe", "old"):
            raise ValueError(f"unknown RV32 core {core!r}")
        self.cpu = Core() if core == "pipe" else _Old()
        self.rom = firmware.image(profile)
        self.shared = Scoreboard()
        self.shared.memory[:] = firmware.data()
        self.cfg = control.Control()
        self.engine = _copy()
        self.dma = next(self.engine)
        self.active = None
        self.sent = False
        self.cfg_write = False
        self.boot = None

    def _master(self, ready):
        out = dict.fromkeys(LITE, 0)
        req = self.active
        if req:
            if self.sent:
                out["bready" if req.write_en else "rready"] = ready
            elif req.write_en:
                out.update(awvalid=1, awaddr=req.addr, wvalid=1, wdata=req.req_data, wstrb=req.strb)
            else:
                out.update(arvalid=1, araddr=req.addr, arprot=4*req.fetch)
        return out

    def _route(self, master, cfg, ram):
        # Only the VALID strobes are decoded. Response READY is broadcast.
        read = master["araddr"]
        boot = firmware.BASE <= read < firmware.BASE + firmware.SIZE
        ctrl_r = read >> 4 == firmware.CONTROL >> 4
        ctrl_a = master["awaddr"] >> 4 == firmware.CONTROL >> 4
        ctrl_w = ctrl_a if master["awvalid"] else self.cfg_write
        reqs = {}
        for prefix, ar, aw, w in (("cfg_", ctrl_r, ctrl_a, ctrl_w),
                                  ("c_", not (ctrl_r or boot), not ctrl_a, not ctrl_w)):
            offered = dict(master, arvalid=int(ar and master["arvalid"]),
                           awvalid=int(aw and master["awvalid"]), wvalid=int(w and master["wvalid"]))
            reqs.update(lines(prefix, offered))
        reply = dict.fromkeys(DEVICE, 0)
        reply.update(arready=1 if boot else (cfg if ctrl_r else ram)["arready"],
                     awready=(cfg if ctrl_a else ram)["awready"],
                     wready=(cfg if ctrl_w else ram)["wready"])
        if self.boot is not None:
            reply.update(rvalid=1, rdata=self.boot)
        for device in (cfg, ram):
            if device["rvalid"]:
                reply.update(rvalid=1, rresp=device["rresp"], rdata=device["rdata"])
            if device["bvalid"]:
                reply.update(bvalid=1, bresp=device["bresp"])
        return reqs | lines("m0_", master | reply)

    def observe(self, pins):
        ram = self.shared.observe(pins)
        cfg = self.cfg.outputs()
        status = {p: self.dma[p] for p in STATUS}
        inputs = dict(rst=pins["rst"], msip=0, mtip=0, meip=status["irq"])
        cpu = self.cpu.outputs(inputs)
        bus = self._route(self._master(cpu["rsp_ready"]), cfg, port("c_", ram))
        local_pins = {k: cpu.pop(k) for k in _BUS}
        local_pins["req_data"] = local_pins.pop("wdata")
        local_pins.update(req_ready=int(self.active is None), rsp_valid=0, rsp_data=0, rsp_error=0)
        if self.active and self.sent:
            ch = "m0_b" if self.active.write_en else "m0_r"
            if bus[ch+"valid"]:
                error = int(bus[ch+"resp"] != 0)
                local_pins.update(rsp_valid=1, rsp_error=error,
                                  rsp_data=0 if self.active.write_en or error else bus["m0_rdata"])
        out = bus | cpu | status | lines("local_", local_pins)
        out.update(lines("cfg_", {k: cfg[k] for k in DEVICE}))
        out.update({k: cfg[k] for k in CMD})
        out.update(lines("d_", {k: self.dma[k] for k in MASTER}))
        ram["probe_ram"] = ram.pop("probe")
        ram["mem_rd_data"] = ram.pop("rd_data")
        return out | ram | dict(probe_rom=0, meip=status["irq"])

    def advance(self, pins, pre):
        """Advance every model from the same immutable pre-edge observation."""
        self.cpu.step(dict(rst=pins["rst"], meip=pre["meip"], msip=0, mtip=0,
                           req_ready=pre["local_req_ready"], rsp_valid=pre["local_rsp_valid"],
                           rsp_error=pre["local_rsp_error"], rdata=pre["local_rsp_data"]))
        self.cfg.step(port("cfg_", pre) | {k: pre[k] for k in STATUS} | dict(rst=pins["rst"]))
        self.shared.step(pins | pre)
        if pins["rst"]:
            return  # The only reset is the power-on edge.
        self.dma = self.engine.send(port("d_", pre) | {k: pre[k] for k in CMD})
        self.boot = None
        if pre["local_req_valid"]:
            local_pins = port("local_", pre)
            req = Request(**{k: local_pins[k] for k in Request.__annotations__})
            if not local_pins["req_ready"] or req.size_code != 2 or not req.legal():
                raise ValueError(f"unexpected local transaction {req}")
            self.active = req
        elif self.active and not self.sent:
            if self.active.write_en:
                if not (pre["m0_awready"] and pre["m0_wready"]):
                    raise ValueError("expected paired CPU write acceptance")
                self.cfg_write = self.active.addr >> 4 == firmware.CONTROL >> 4
            else:
                if not pre["m0_arready"]:
                    raise ValueError("unexpected CPU AR stall")
                offset = self.active.addr - firmware.BASE
                if 0 <= offset < len(self.rom):
                    self.boot = unpack_from("<I", self.rom, offset)[0]
            self.sent = True
        elif pre["local_rsp_ready"] and pre["local_rsp_valid"]:
            self.active, self.sent = None, False


def _dma_rows(rows):
    for pins, post, pre in rows:
        inputs = dict(rst=pins["rst"])
        if pre:
            inputs.update({k: pre[k] for k in CMD})
            inputs.update({k: pre["d_"+k] for k in SLAVE})
        yield inputs, post | port("d_", post), pre | port("d_", pre) if pre else None


def trace(core, profile):
    """Generate reset through CPU retirement of the exit write, excluding scans."""
    board = _Board(core, profile)
    rows = []
    pins = dict(rst=1, inject=int(profile == "retry"), scan=0, scan_addr=0)
    pre = board.observe(pins)
    for n in range(1, 20001):
        board.advance(pins, pre)
        post = board.observe(pins)
        rows.append((pins, post, pre if n > 1 else None))
        if pre["trap"] and not pre["interrupt"]:
            raise ValueError(f"sample {n}: CPU trap at {pre['pc']:#x}")
        if pre["retire"] and pre["wmask"] and pre["mem_addr"] == firmware.EXIT:
            if pre["mem_data"] != 1 or board.shared.word(firmware.EXIT-firmware.DATA) != 1:
                raise ValueError(f"sample {n}: firmware exit {pre['mem_data']}")
            task.check(_dma_rows(rows))
            return rows
        pins = dict(pins, rst=0)
        pre = post.copy()
    raise ValueError(f"{core}/{profile}: firmware timeout")
