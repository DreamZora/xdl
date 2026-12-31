"""Cycle oracle for the four DMA registers. No dependence on the transfer engine."""
from collections import deque

SOURCES = ["examples/dma/DmaControl.xum"]
GRAPH = {"DmaControl": {}}
INPUTS = dict(rst=1, awvalid=1, awaddr=32, awprot=3, wvalid=1, wdata=32, wstrb=4,
              bready=1, arvalid=1, araddr=32, arprot=3, rready=1, busy=1, done=1, error=1)
OUTPUTS = dict(awready=1, wready=1, bvalid=1, bresp=2, arready=1, rvalid=1, rdata=32,
               rresp=2, start=1, ack=1, src=32, dst=32, length=32)
SRC, DST, LENGTH, COMMAND = 0x2000, 0x2004, 0x2008, 0x200C
REGISTERS = {SRC: "src", DST: "dst", LENGTH: "length"}
IDLE = dict.fromkeys(INPUTS, 0)


class Control:
    def __init__(self):
        self._reset()

    def _reset(self):
        self.fields = dict.fromkeys(REGISTERS.values(), 0)
        self.address = deque()
        self.data = deque()
        self.write_reply = None
        self.read_reply = None
        self.pulse = None

    def outputs(self):
        data, code = self.read_reply or (0, 0)
        return self.fields | dict(
            awready=int(self.write_reply is None and not self.address),
            wready=int(self.write_reply is None and not self.data),
            bvalid=int(self.write_reply is not None), bresp=self.write_reply or 0,
            arready=int(self.read_reply is None), rvalid=int(self.read_reply is not None),
            rdata=data, rresp=code, start=int(self.pulse == "start"), ack=int(self.pulse == "ack"))

    def _write(self, addr, value, mask, status):
        if mask != 15 or status & 1:
            return 2
        if addr in REGISTERS:
            self.fields[REGISTERS[addr]] = value
        elif addr == COMMAND and value == 1 and status == 0:
            self.pulse = "start"
        elif addr == COMMAND and value == 2:
            self.pulse = "ack"
        else:
            return 2
        return 0

    def step(self, pins):
        old = self.outputs()
        if pins["rst"]:
            self._reset()
            return pins, self.outputs(), old
        self.pulse = None
        status = pins["busy"] + 2*pins["done"] + 4*pins["error"]
        if old["rvalid"] and pins["rready"]:
            self.read_reply = None
        if old["bvalid"] and pins["bready"]:
            self.write_reply = None
        if old["arready"] and pins["arvalid"]:
            values = {a: self.fields[k] for a, k in REGISTERS.items()} | {COMMAND: status}
            addr = pins["araddr"]
            self.read_reply = values.get(addr, 0), 0 if addr in values else 2
        if old["awready"] and pins["awvalid"]:
            self.address.append(pins["awaddr"])
        if old["wready"] and pins["wvalid"]:
            self.data.append((pins["wdata"], pins["wstrb"]))
        if self.address and self.data:
            self.write_reply = self._write(self.address.popleft(), *self.data.popleft(), status)
        return pins, self.outputs(), old
