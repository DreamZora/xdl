"""Compose independent instruction, transaction and pin models on one clock."""
from collections import deque

from ..interconnect.model import Fabric, DEVICE, MASTER
from ..interconnect.replay import design as cpu_design
from ..rv32.contract import BASE
from . import basic, bridge, firmware, uart
from .core import Processor

COMMAND = dict(psel=1, penable=1, **bridge.COMMAND)
RESPONSE = dict(pready=1, pslverr=1, prdata=32)
EXTRAS = {"scale": 76, "scale_plus": 77}


def parts(name):
    result = {"uart": uart, "gpio": basic.Gpio, "pwm_unit": basic.Pwm, "timer": basic.Timer}
    if name != "basic":
        from . import i2c, spi, watchdog
        result.update(spi=spi, i2c=i2c, watchdog=watchdog)
    return result


def design(name):
    ports, graph, links = cpu_design("cpu")
    ports.name = "Mcu"
    for pin in DEVICE:
        ports.outputs["s2_"+pin] = ports.inputs.pop("s2_"+pin)
    del links["s2_"]
    ports.outputs.update(COMMAND | RESPONSE)
    graph["Mcu"] = dict(soc="CoreFabric", bridge="AxiApb")
    graph.update(bridge.GRAPH)
    for child, unit in parts(name).items():
        graph["Mcu"][child] = next(iter(unit.GRAPH))
        graph.update(unit.GRAPH)
        ports.inputs.update({p: w for p, w in unit.INPUTS.items() if p not in COMMAND})
        ports.outputs.update({p: w for p, w in unit.OUTPUTS.items() if p not in RESPONSE})
    if name == "moved":
        symbol = graph["CoreAxi"]["bridge"]
        graph["CoreAxi"] = dict(graph["CoreAxi"], bridge="AxiBridge$CLEAR_WORD$2049")
        graph["AxiBridge$CLEAR_WORD$2049"] = graph.pop(symbol)
    graph["Mcu"].update({f"extra{i}": "ApbGpio" for i in range(EXTRAS.get(name, 0))})
    return ports, graph, links


def port(prefix, pins):
    return {p.removeprefix(prefix): v for p, v in pins.items() if p.startswith(prefix)}


def lines(prefix, pins):
    return {prefix+p: v for p, v in pins.items()}


class Board:
    def __init__(self, name):
        self.base = 0x2000 if name == "moved" else 0x1000
        self.cpu = Processor(self.base)
        self.bus = Fabric(2, [(BASE, 1024), (BASE+1024, 1024), (self.base, 4096)])
        self.bridge = bridge.Bridge()
        self.parts = [getattr(p, "Model", p)() for p in parts(name).values()]
        self.extra = [bytearray(4) for _ in range(EXTRAS.get(name, 0))]

    def peripherals(self, pins, tick):
        # APB returns live data in ACCESS. After the edge the address may change.
        req = {p: v for p, v in self.bridge.outputs().items() if p in COMMAND}
        index, offset = divmod(req["paddr"] - self.base, 16)
        result = dict(pready=1, pslverr=req["psel"] & req["penable"], prdata=0)
        for i, device in enumerate(self.parts):
            local = pins | req | dict(paddr=offset, psel=int(i == index and req["psel"]))
            out = device.step(local)[2] if tick else device.outputs(local)
            if local["psel"]:
                result.update(out)
            else:
                result.update({p: val for p, val in out.items() if p not in RESPONSE})
        bank = index - len(self.parts)
        if tick and pins["rst"]:
            for word in self.extra:
                word[:] = bytes(4)
        if 0 <= bank < len(self.extra) and req["psel"] and req["penable"]:
            word = self.extra[bank]
            if offset == 0:
                result["pslverr"] = 0
                if not req["pwrite"]:
                    result["prdata"] = int.from_bytes(word, "little")
                elif tick and not pins["rst"]:
                    for lane, data in enumerate(req["pwdata"].to_bytes(4, "little")):
                        if req["pstrb"] >> lane & 1:
                            word[lane] = data
            elif offset == 4 and not req["pwrite"]:
                result.update(pslverr=0, prdata=pins["gpio_in"])
        return result | req

    def observe(self, pins, tick=False):
        core = self.cpu.outputs()
        target = self.bridge.outputs()
        outputs = self.bus.outputs() | self.peripherals(pins, tick)
        outputs.update(lines("s2_", {p: target[p] for p in DEVICE}))
        outputs.update({("m0_" if p in MASTER else "") + p: v for p, v in core.items()})
        return outputs

    def step(self, pins):
        before = self.observe(pins, tick=True)
        self.cpu.step(dict(port("m0_", before), rst=pins["rst"]))
        self.bus.step(pins | before)
        self.bridge.step(port("s2_", before) | {p: before[p] for p in RESPONSE} | {"rst": pins["rst"]})
        return pins, self.observe(pins), before


class Memory:
    """Two zero-wait AXI targets. A reply appears one cycle after a request."""
    def __init__(self, image):
        self.rom = image.ljust(1024, b"\0")
        self.ram = bytearray(1024)
        self.reply = None

    def inputs(self):
        idle = dict.fromkeys(DEVICE, 0) | dict(arready=1, awready=1, wready=1)
        return lines("s0_", idle) | lines("s1_", idle) | (self.reply or {})

    def step(self, before):
        if self.reply:
            key = next(p for p in self.reply if p.endswith("valid"))
            if not before[key[:-5]+"ready"]:
                raise ValueError("expected registered target response acceptance")
            self.reply = None
        for i, mem in enumerate((self.rom, self.ram)):
            prefix = f"s{i}_"
            p = port(prefix, before)
            if p["awvalid"] != p["wvalid"] or p["awvalid"] + p["arvalid"] > 1:
                raise ValueError("expected a single complete memory request")
            if p["arvalid"] or p["awvalid"]:
                address = p["araddr"] if p["arvalid"] else p["awaddr"]
                offset = address - BASE - i*1024
                if offset % 4 or not 0 <= offset < 1024 or self.reply:
                    raise ValueError(f"misrouted memory request {address:#x}")
                if p["arvalid"]:
                    data = int.from_bytes(mem[offset:offset+4], "little")
                    self.reply = lines(prefix, dict(rvalid=1, rdata=data))
                else:
                    if not i:
                        raise ValueError("unexpected ROM write")
                    for j in range(4):
                        if p["wstrb"] & 1 << j:
                            mem[offset+j] = p["wdata"] >> (8*j) & 255
                    self.reply = lines(prefix, dict(bvalid=1))


def requests(base, count):
    """Probe the other page, an APB hole, and a mis-sized PWM register write."""
    yield (0x2000 if base == 0x1000 else 0x1000), None, 3, 0
    yield base+0xf00, None, 2, 0
    yield base+0x24, 7, 2, 0
    for i in range(count):
        yield base+0x70+16*i, 0x5A000001+i, 0, 0
    for i in reversed(range(count)):
        yield base+0x70+16*i, None, 0, 0x5A000001+i


class Tester:
    def __init__(self, queue):
        self.queue = deque(queue)
        self.sent = False

    def inputs(self):
        pins = dict.fromkeys(MASTER, 0)
        if self.queue:
            addr, value, _, _ = self.queue[0]
            if self.sent:
                pins["rready" if value is None else "bready"] = 1
            elif value is None:
                pins.update(araddr=addr, arvalid=1)
            else:
                pins.update(awvalid=1, awaddr=addr, wvalid=1, wdata=value,
                            wstrb=1 if value == 7 else 15)
        return lines("m1_", pins)

    def step(self, before):
        if not self.queue:
            return
        addr, value, code, data = self.queue[0]
        p = port("m1_", before)
        if not self.sent:
            if not (p["arready"] if value is None else p["awready"] and p["wready"]):
                raise ValueError(f"unexpected m1 backpressure {addr:#x}")
            self.sent = True
        elif p["bvalid"] or p["rvalid"]:
            if (p["bvalid"] != int(value is not None) or p["bresp"]+p["rresp"] != code
                    or p["rdata"] != data):
                raise ValueError(f"wrong m1 completion at {addr:#x}")
            self.queue.popleft()
            self.sent = False


def trace(name, image, *, reboot=False, stop_on_fault=False):
    board, mem = Board(name), Memory(image)
    full = name != "basic"
    if full:
        from . import i2c, spi
        serial = [spi.Peer(), i2c.Peer()]
    else:
        serial = []
    client = Tester(requests(board.base, len(board.extra)))
    rx = deque()
    rows = []
    exited = restarting = False
    restart_edge = None
    for n in range(1, 5001):
        reset = n == 1 or restart_edge == n
        inputs = lines("m1_", dict.fromkeys(MASTER, 0)) if reset else client.inputs()
        inputs.update(rst=int(reset), gpio_in=0x35, rx=rx.popleft() if rx else 1)
        for peer in serial:
            inputs.update(peer.inputs())
        row = board.step(inputs | mem.inputs())
        rows.append(row)
        _, after, pre = row
        if reset:
            if after["gpio_out"] or after["pwm"] or not after["tx"] or after["timer_irq"]:
                raise ValueError(f"sample {n}: bad power-on state")
            continue
        client.step(pre)
        mem.step(pre)
        for peer in serial:
            peer.step(after)
        if pre["penable"] and pre["pwrite"] and pre["paddr"] == board.base:
            rx.extend([1]*16 + uart.frame(0x5a))
        if reboot and not restarting and after["pwm"]:
            # Arm only after real output activity. Controller outside the DUT
            # records the reason and feeds the pulse into next edge's reset.
            client = Tester([(board.base+0x60, 12, 0, 0)])
            restarting = True
        if full and after["wd_reset"]:
            if not reboot or restart_edge is not None or not after["wd_cause"]:
                raise ValueError(f"sample {n}: unexpected watchdog event")
            restart_edge = n+1
            client = Tester(requests(board.base, 0))
            mem.reply = None
            serial = [spi.Peer(), i2c.Peer()]
            rx.clear()
        if pre["fault"]:
            if stop_on_fault:
                return rows
            raise ValueError(f"sample {n}: CPU fault at {pre['pc']:#x}")
        if pre["retire"] and pre["wmask"] and pre["mem_addr"] == firmware.EXIT:
            if pre["mem_data"] != 1:
                raise ValueError(f"firmware failure code {pre['mem_data']}")
            exited = True
        if exited and pre["retire"] and not client.queue:
            expected = (1).to_bytes(4, "little") + (0x321).to_bytes(4, "little") + bytes(1016)
            if mem.ram != expected or mem.reply or reboot != bool(restart_edge):
                raise ValueError("final RAM, restart count or pending response")
            return rows
    raise ValueError(f"{name} simulation did not drain")


def suite(name, image):
    rows = trace(name, image)
    from .audit import audit
    return rows, audit(name, rows)
