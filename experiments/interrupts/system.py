"""Drive a single-clock board, delivering a second GPIO edge during service."""
from collections import deque

from ..interconnect.model import MASTER
from ..mcu import i2c, spi, system, uart
from . import controller, firmware, timer
from .core import Processor


class Board(system.Board):
    def __init__(self, io_base):
        if io_base not in (0x1000, 0x2000):
            raise ValueError("unsupported interrupt page")
        super().__init__("full" if io_base == 0x1000 else "moved")
        self.cpu = Processor(io_base)
        self.parts.extend([controller.Model(), timer.Mtime(), timer.Msip()])

    def observe(self, pins, tick=False):
        # Read all sources before ticking any part of the fabric. This keeps
        # a UART pop and a controller observation on the same sampled edge.
        devices = self.peripherals(pins | dict(sources=0), False)
        sources = (devices["uart_irq"] | (pins["gpio_in"] & 1) << 1 |
                   devices["spi_irq"] << 2 | devices["i2c_irq"] << 3)
        signals = self.peripherals(pins | dict(sources=sources), tick)
        self.cpu.pending = signals["msip"] << 3 | signals["mtip"] << 7 | signals["meip"] << 11
        core = self.cpu.outputs()
        target = self.bridge.outputs()
        signals.update(self.bus.outputs())
        signals.update(system.lines("s2_", {p: target[p] for p in system.DEVICE}))
        signals.update({("m0_" if p in MASTER else "") + p: v for p, v in core.items()})
        return signals


class Environment:
    def __init__(self, image, base):
        self.base = base
        self.memory = system.Memory(image)
        self.serial = [spi.Peer(), i2c.Peer()]
        self.rx = deque()
        self.edges = set()
        self.retriggered = False

    def inputs(self, n):
        idle = system.lines("m1_", dict.fromkeys(MASTER, 0))
        pins = idle | self.memory.inputs() | dict(rst=int(n == 1), gpio_in=int(n in self.edges),
                                                  rx=self.rx.popleft() if self.rx else 1)
        for peer in self.serial:
            pins.update(peer.inputs())
        return pins

    def step(self, n, post, pre):
        if n == 1:
            return
        self.memory.step(pre)
        for peer in self.serial:
            peer.step(post)
        if pre["psel"] and pre["penable"] and pre["pready"] and not pre["pslverr"]:
            if pre["pwrite"] and pre["paddr"] == self.base:
                self.rx.extend([1]*16 + uart.frame(0x5a))
                self.edges.add(n+2)
            if not self.retriggered and post["irq_active"] == 2:
                self.edges.add(n+2)
                self.retriggered = True


def trace(image, io_base=0x1000, *, stop_on_exception=False):
    board = Board(io_base)
    world = Environment(image, io_base)
    rows = []
    for n in range(1, 6001):
        row = board.step(world.inputs(n))
        rows.append(row)
        _, after, pre = row
        world.step(n, after, pre)
        if pre["trap"] and not pre["interrupt"]:
            if stop_on_exception:
                return rows
            raise ValueError(f"sample {n}: exception {after['mcause']} at {pre['pc']:#x}")
        if pre["retire"] and pre["wmask"] and pre["mem_addr"] == firmware.EXIT:
            if world.memory.ram != firmware.ram() or world.memory.reply or pre["mem_data"] != 1:
                raise ValueError(f"sample {n}: bad RAM or exit {pre['mem_data']}")
            return rows
    raise ValueError("firmware timeout")
