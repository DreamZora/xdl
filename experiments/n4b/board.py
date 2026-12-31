"""Predict every SoC pin from firmware and raw input bytes, without running Xumi."""
from struct import pack, unpack_from

from ..interconnect.generate import FORWARD, REVERSE
from ..interrupts.generate import OBSERVED
from ..mcu import bridge, uart
from ..mcu.system import lines, port
from ..n4a.engine.model import Engine, FINISH
from ..r6c import MASTER, STATUS
from . import dma, firmware
from .control.vectors import Control, Page
from .firmware.audit import _Core

IDLE = dict.fromkeys(STATUS | MASTER | {"clear": 1}, 0)
BUSY = dict(IDLE, busy=1)
DONE = dict(IDLE, done=1, irq=1)
ERROR = dict(IDLE, error=1, irq=1)


def _write(addr, data, *, serial):
    """An independent write address and byte packer join at B."""
    count = (len(data)+3)//4
    aw = dict(awvalid=1, awaddr=addr, awlen=count-1, awsize=2, awburst=1)
    sent = age = 0
    while aw or sent < len(data):
        word = data[sent:sent+4]
        offer = BUSY | aw
        age += 1
        if word and (not serial or age >= len(word)):
            offer.update(wvalid=1, wdata=int.from_bytes(word, "little"),
                         wstrb=(1 << len(word))-1, wlast=int(sent+len(word) == len(data)))
        pins = yield offer
        if pins["awready"]:
            aw = {}
        if offer["wvalid"] and pins["wready"]:
            sent += len(word)
            age = 0
    while True:
        pins = yield dict(BUSY, bready=1)
        if pins["bvalid"]:
            return pins["bresp"]


def _job(addr, engine):
    for start, size in ((64, 189), (256, 135)):
        for i in range(0, size, 16):
            count = min(4, (size-i+3)//4)
            ar = dict(BUSY, arvalid=1, araddr=addr+start+i, arlen=count-1, arsize=2, arburst=1)
            while not (yield ar)["arready"]:
                pass
            for j in range(count):
                while True:
                    pins = yield dict(BUSY, rready=1)
                    if pins["rvalid"]:
                        break
                if pins["rresp"] or pins["rlast"] != int(j+1 == count):
                    raise ValueError("unexpected RAM read failure")
    yield dict(BUSY, clear=1)
    for _ in range(FINISH+1):
        yield BUSY
    # The reference layer is evaluated from the bytes accepted on R.
    sums = pack("<175i", *engine.case.sums)
    quantized = pack("<175b", *engine.case.quantized)
    for start, data, serial in ((512, sums, False), (1280, quantized, True)):
        for i in range(0, len(data), 16):
            failed = yield from _write(addr+start+i, data[i:i+16], serial=serial)
            if failed:
                return ERROR
    return DONE


def _jobs(engine):
    while True:
        cmd = yield IDLE
        if cmd["start"]:
            result = yield from _job(cmd["base"], engine)
            while not (yield result)["ack"]:
                pass


def _target(addr):
    if firmware.BASE <= addr < firmware.BASE+firmware.SIZE:
        return "boot"
    if firmware.CONTROL <= addr < firmware.CONTROL+16:
        return "cfg_"
    if firmware.UART <= addr < firmware.UART+16:
        return "uart_"
    return "c_"


class Board:
    """Each submodel advances from the same pre-edge snapshot."""
    def __init__(self, profile):
        self.rom = firmware.image(profile)
        self.cpu, self.control, self.ram = _Core(), Control(), Page()
        self.apb, self.uart, self.engine = bridge.Bridge(), uart.Model(), Engine()
        self._reset()

    def _reset(self):
        self.stream = _jobs(self.engine)
        self.task = next(self.stream)
        self.offset = 0
        self.boot = None
        self.destination = "c_"

    def observe(self, pins):
        cfg, serial = self.control.observe(), self.apb.outputs()
        ram = self.ram.observe(pins)
        status = {k: self.task[k] for k in STATUS}
        self.cpu.pending = status["irq"] << 11
        cpu = self.cpu.outputs()
        master = {k: cpu[k] for k in FORWARD}
        read, write = _target(cpu["araddr"]), _target(cpu["awaddr"])
        data = write if cpu["awvalid"] else self.destination
        devices = {"cfg_": cfg, "uart_": serial, "c_": port("c_", ram)}
        out = {}
        for key in devices:
            req = dict(master, arvalid=int(master["arvalid"] and read == key),
                       awvalid=int(master["awvalid"] and write == key),
                       wvalid=int(master["wvalid"] and data == key))
            out.update(lines(key, req | {p: devices[key][p] for p in REVERSE}))
        reply = dict.fromkeys(REVERSE, 0)
        reply.update(arready=1 if read == "boot" else devices[read]["arready"],
                     awready=devices[write]["awready"], wready=devices[data]["wready"])
        if self.boot is not None:
            reply.update(rvalid=1, rdata=self.boot)
        for dev in devices.values():
            for ch in ("r", "b"):
                if dev[ch+"valid"]:
                    if reply[ch+"valid"]:
                        raise ValueError("multiple CPU responses")
                    for key in (ch+"valid", ch+"resp"):
                        reply[key] = dev[key]
                    if ch == "r":
                        reply["rdata"] = dev["rdata"]
        out.update(lines("m0_", master | reply))
        offer = self.cpu.offer if not cpu["trap"] else None
        op, addr, mask, word = offer or ("", 0, 0, 0)
        local = dict(req_valid=int(bool(offer)), addr=addr, size_code=2 if offer else 0,
                     write_en=int(op == "W"), strb=mask, req_data=word, fetch=int(op == "F"),
                     req_ready=int(not self.cpu.wait), rsp_ready=int(self.cpu.wait),
                     rsp_valid=reply["rvalid"] | reply["bvalid"], rsp_data=reply["rdata"],
                     rsp_error=int(bool(reply["rresp"] | reply["bresp"])))
        out.update(lines("local_", local))
        out.update({k: cpu[k] for k in OBSERVED})
        out.update({k: cfg[k] for k in ("base", "start", "ack")})
        out.update(lines("d_", {k: self.task[k] for k in MASTER}))
        out.update(status, meip=status["irq"], tx=self.uart.tx, clear=self.task["clear"])
        engine = self.engine.observe(dict(index=0, clear=self.task["clear"]))
        out.update({k: engine[k] for k in dma.DEBUG if k != "clear"})
        ram["mem_rd_data"] = ram.pop("rd_data")
        ram["probe_ram"] = ram.pop("probe")
        rom_index = 4*(pins["scan_addr"] % 256)
        out["probe_rom"] = unpack_from("<I", self.rom, rom_index)[0] if pins["scan"] else 0
        return out | ram

    def advance(self, pins, pre):
        rst = pins["rst"]
        self.cpu.step(dict(rst=rst, **port("m0_", pre)))
        cfg = port("cfg_", pre) | {k: pre[k] for k in STATUS}
        self.control.step(cfg | dict(rst=rst))
        self.ram.step(pins | pre)
        command = self.apb.outputs()
        local = dict(command, paddr=command["paddr"] % 16, rst=rst, rx=1)
        _, _, response = self.uart.step(local)
        self.apb.step(port("uart_", pre) | response | dict(rst=rst))

        if pre["d_arvalid"] and pre["d_arready"]:
            offset = (pre["d_araddr"]-firmware.RAM) % 2048
            self.offset = 256+offset-64 if offset < 256 else 512+offset-256
        load = pre["d_rvalid"] & pre["d_rready"]
        self.engine.step(dict(rst=rst, clear=pre["clear"], index=0, load=load,
                              offset=self.offset, data_in=pre["d_rdata"]))
        if rst:
            self._reset()
            return
        self.offset += 4*load
        cmd = {k: pre[k] for k in ("base", "start", "ack")}
        self.task = self.stream.send(port("d_", pre) | cmd)
        self.boot = None
        if pre["m0_awvalid"]:
            self.destination = _target(pre["m0_awaddr"])
        if pre["m0_arvalid"] and _target(pre["m0_araddr"]) == "boot":
            self.boot = unpack_from("<I", self.rom, pre["m0_araddr"]-firmware.BASE)[0]


def trace(profile):
    board = Board(profile)
    pins = dict(rst=1, inject=int(profile.endswith("_retry")), scan=0, scan_addr=0)
    pre = board.observe(pins)
    for n in range(1, 60001):
        board.advance(pins, pre)
        post = board.observe(pins)
        yield pins.copy(), post.copy(), pre if n > 1 else None
        if pre["trap"] and not pre["interrupt"]:
            raise ValueError(f"sample {n}: synchronous trap {pre['pc']:#x}")
        if pre["retire"] and pre["wmask"] and pre["mem_addr"] == firmware.EXIT:
            if pre["pc"] != firmware.FINISH or pre["mem_data"] != 1:
                raise ValueError(f"sample {n}: CPU failure {pre['mem_data']}")
            break
        pins = dict(pins, rst=0)
        pre = post
    else:
        raise ValueError(f"{profile}: reference timeout")
    for i in range(len(board.ram.memory)//4):
        pins = dict(pins, rst=1, scan=1, scan_addr=i)
        pre = board.observe(pins)
        board.advance(pins, pre)
        yield pins, board.observe(pins), pre
