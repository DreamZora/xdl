"""R5.3 single-issue AHB reference for the two successful word-only programs."""
from ..interconnect.model import MASTER
from ..interrupts import firmware, system
from ..interrupts.core import Processor as InterruptProcessor
from ..mcu.system import RESPONSE, lines, port
from ..rv32.contract import BASE


class Processor(InterruptProcessor):
    def outputs(self):
        idle = dict(htrans=0, haddr=0, hsize=0, hwrite=0, hwdata=0,
                    hprot=3, hburst=0, hmastlock=0)
        return idle | {k: v for k, v in super().outputs().items() if k not in MASTER}

    def _transfer(self, op, addr, mask=15, data=0):
        if mask != 15 or addr % 4:
            raise ValueError(f"expected aligned word at {addr:#x}")
        yield {}  # Local issue. A pending interrupt can cancel a fetch here.
        pins = yield dict(htrans=2, haddr=addr, hsize=2, hwrite=int(op == "W"),
                          hprot=2 if op == "F" else 3)
        if not pins["hready"]:
            raise ValueError("unexpected address stall")
        while True:
            pins = yield dict(hwdata=data if op == "W" else 0)
            if pins["hready"]:
                return pins["hresp"], pins["hrdata"]


def _target(addr):
    if BASE <= addr < BASE + 2048:
        return "s0_" if addr < BASE + 1024 else "s1_"
    if 0x1000 <= addr < 0x2000:
        return "s2_"
    raise ValueError(f"unmapped address {addr:#x}")


class Fabric:
    """Accept one address, issue one leaf request, then consume its response."""
    def __init__(self, fast):
        self.fast = fast
        self._reset()

    def _reset(self):
        self.address = None
        self.sent = False
        self.result = None

    def outputs(self):
        return {f"s{i}_{pin}": 0 for i in range(3) for pin in MASTER}

    def drive(self, pins):
        # The board has now sampled both CPU HWDATA and the APB bridge.
        out = dict(hready=1, hresp=0, hrdata=0)
        if self.address is None:
            return out
        if self.result is not None:
            return dict(out, hrdata=self.result)

        addr, write, fetch = self.address
        prefix = _target(addr)
        out["hready"] = 0
        if self.sent:
            ch = "b" if write else "r"
            out[prefix+ch+"ready"] = 1
            if self.fast and pins[prefix+ch+"valid"]:
                out.update(hready=1, hrdata=0 if write else pins[prefix+"rdata"])
        elif write:
            out.update(lines(prefix, dict(awvalid=1, awaddr=addr, wvalid=1,
                                          wdata=pins["hwdata"], wstrb=15)))
        else:
            out.update(lines(prefix, dict(arvalid=1, araddr=addr, arprot=4 if fetch else 0)))
        return out

    def step(self, pins):
        if pins["rst"]:
            self._reset()
        elif self.address is None:
            if pins["htrans"]:
                self.address = pins["haddr"], pins["hwrite"], pins["hprot"] == 2
        elif self.result is not None:
            self.result = self.address = None
        else:
            addr, write, _ = self.address
            leaf = port(_target(addr), pins)
            ch = "b" if write else "r"
            if not self.sent:
                ready = leaf["awready"] and leaf["wready"] if write else leaf["arready"]
                if not ready:
                    raise ValueError(f"unexpected leaf stall at {addr:#x}")
                self.sent = True
            elif leaf[ch+"valid"]:
                if leaf[ch+"resp"]:
                    raise ValueError(f"unexpected leaf error at {addr:#x}")
                self.sent = False
                if self.fast:
                    self.address = None
                else:
                    self.result = 0 if write else leaf["rdata"]


class Board(system.Board):
    def __init__(self, fast):
        super().__init__(0x1000)
        self.cpu = Processor(self.base)
        self.bus = Fabric(fast)

    def observe(self, pins, tick=False):
        out = super().observe(pins, tick)
        return out | self.bus.drive(pins | out)

    def step(self, pins):
        pre = self.observe(pins, tick=True)
        sampled = pins | pre
        self.cpu.step(sampled)
        self.bus.step(sampled)
        self.bridge.step(port("s2_", pre) | {p: pre[p] for p in RESPONSE} | {"rst": pins["rst"]})
        return pins, self.observe(pins), pre


def trace(image: bytes, *, fast=False):
    board = Board(fast)
    world = system.Environment(image, board.base)
    rows = []
    for n in range(1, 6001):
        pins = {k: v for k, v in world.inputs(n).items() if not k.startswith("m1_")}
        row = board.step(pins)
        _, post, pre = row
        world.step(n, post, pre)
        if fast:
            # The native ROM/RAM replies become visible immediately after
            # this edge. Only bypassed AHB returns depend on those new pins.
            post.update(board.bus.drive(world.memory.inputs() | post))
        rows.append(row)
        if pre["trap"] and not pre["interrupt"]:
            raise ValueError(f"sample {n}: exception {post['mcause']} at {pre['pc']:#x}")
        if pre["retire"] and pre["wmask"] and pre["mem_addr"] == firmware.EXIT:
            if world.memory.ram != firmware.ram() or world.memory.reply or pre["mem_data"] != 1:
                raise ValueError(f"sample {n}: bad RAM or exit {pre['mem_data']}")
            return rows
    raise ValueError("firmware timeout")
