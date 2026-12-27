"""R6b firmware oracle. Reuse the R5 platform and replace only the bus initiator."""
from ..interconnect.model import MASTER
from ..interrupts import firmware, local, system
from ..r5 import model as ahb
from .model import Core

BUSES = ("axi", "ahb", "fast")
LOCAL = {"req_valid", "fetch", "addr", "write_en", "size_code", "strb", "wdata", "rsp_ready"}
VISIBLE = tuple(name for name in local.OUTPUTS if name not in LOCAL)
IDLE_AHB = dict(htrans=0, haddr=0, hsize=0, hwrite=0, hwdata=0, hprot=3, hburst=0, hmastlock=0)


class Initiator:
    """One outstanding aligned word. Only the two original, successful images are supported."""

    def __init__(self, axi):
        self.core = Core()
        self.axi = axi
        self.pending = 0  # Live interrupt levels assigned by system.Board.observe.
        self.request = None
        self.unsent = set()

    def _inputs(self, bus=None):
        pins = dict(rst=0, req_ready=int(self.request is None), rsp_valid=0, rsp_error=0, rdata=0,
                    meip=self.pending >> 11 & 1, mtip=self.pending >> 7 & 1, msip=self.pending >> 3 & 1)
        if bus is None:
            return pins
        pins["rst"] = bus["rst"]
        if self.request is None or self.unsent:
            return pins
        write = self.request["write_en"]
        if self.axi:
            ch = "b" if write else "r"
            valid, error = bus[ch+"valid"], bus[ch+"resp"]
            data = 0 if write else bus["rdata"]
        else:
            valid, error = bus["hready"], bus["hresp"]
            data = 0 if write else bus["hrdata"]
        if valid and error and not pins["rst"]:
            raise ValueError(f"unexpected bus error at {self.request['addr']:#x}")
        return pins | dict(rsp_valid=valid, rsp_error=int(bool(valid and error)),
                           rdata=data if valid and not error else 0)

    def outputs(self):
        # Local request, ready and commit pins depend only on registered state
        # and live interrupt levels. Replies are sampled by step(), never leaked
        # into the current address or into an early architectural commit.
        core = self.core.outputs(self._inputs())
        master = dict.fromkeys(MASTER, 0) if self.axi else IDLE_AHB.copy()
        req = self.request
        if req is not None:
            addr, write, data = req["addr"], req["write_en"], req["wdata"]
            if self.axi:
                if "ar" in self.unsent:
                    master.update(arvalid=1, araddr=addr, arprot=req["fetch"]*4)
                if "aw" in self.unsent:
                    master.update(awvalid=1, awaddr=addr)
                if "w" in self.unsent:
                    master.update(wvalid=1, wdata=data, wstrb=15)
                if not self.unsent:
                    master["bready" if write else "rready"] = core["rsp_ready"]
            elif self.unsent:
                master.update(htrans=2, haddr=addr, hsize=2, hwrite=write,
                              hprot=2 if req["fetch"] else 3)
            elif write:
                master["hwdata"] = data
        return master | {name: core[name] for name in VISIBLE}

    def step(self, bus):
        pins = self._inputs(bus)
        _, _, out = self.core.step(pins)
        if pins["rst"]:
            self.request = None
            self.unsent.clear()
        elif self.request is None:
            if out["req_valid"]:
                if out["size_code"] != 2 or out["strb"] != 15 or out["addr"] % 4:
                    raise ValueError(f"unexpected narrow request at {out['addr']:#x}")
                self.request = out
                self.unsent = ({"aw", "w"} if out["write_en"] else {"ar"}) if self.axi else {"h"}
        elif self.unsent:
            self.unsent = {ch for ch in self.unsent if not bus[ch+"ready"]}
        elif pins["rsp_valid"]:
            if not out["rsp_ready"]:
                raise ValueError("firmware core did not consume the response")
            self.request = None


def platform(bus):
    if bus not in BUSES:
        raise ValueError(f"unknown R6b bus {bus}")
    board = system.Board(0x1000) if bus == "axi" else ahb.Board(bus == "fast")
    board.cpu = Initiator(bus == "axi")
    return board


def trace(image: bytes, bus: str):
    """Return external memory inputs and all board observations before native wrapping."""
    board = platform(bus)
    world = system.Environment(image, board.base)
    rows = []
    for n in range(1, 6001):
        pins = world.inputs(n)
        if bus != "axi":
            pins = {k: v for k, v in pins.items() if not k.startswith("m1_")}
        _, post, pre = board.step(pins)
        world.step(n, post, pre)
        if bus == "fast":
            # A native memory reply is combinationally visible through the
            # bypass on this same edge. Keep peer and external pins unchanged.
            post = board.observe(pins | world.memory.inputs())
        rows.append((pins, post, pre))
        if pre["trap"] and not pre["interrupt"]:
            raise ValueError(f"sample {n}: exception {post['mcause']} at {pre['pc']:#x}")
        if pre["retire"] and pre["wmask"] and pre["mem_addr"] == firmware.EXIT:
            if world.memory.ram != firmware.ram() or pre["mem_data"] != 1:
                raise ValueError(f"sample {n}: bad RAM or exit {pre['mem_data']}")
            if world.memory.reply or board.cpu.request is not None:
                raise ValueError(f"sample {n}: undrained firmware exit")
            return rows
    raise ValueError("R6b firmware timeout")
