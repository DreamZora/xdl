"""Drive CoreAxi from live AXI replies, including fetched instruction words.

Each yield describes the pins during one cycle. The caller supplies the target
pins sampled on its closing edge. No program image or DUT state is consulted.
"""
from ..axi_lite import cpu
from ..rv32.contract import BASE, Commit
from ..rv32.core.oracle import retirement
from ..rv32.isa.model import MASK, alu, signed


class Processor:
    def __init__(self, io_base=0x1000):
        self.clear = io_base + 4
        self._reset()

    def _reset(self):
        self._cycles = self._run()
        self._pins = next(self._cycles)

    def outputs(self):
        return cpu.IDLE | self._pins

    def step(self, inputs):
        if inputs["rst"]:
            self._reset()
        else:
            self._pins = self._cycles.send(inputs)

    def _transfer(self, op, addr, mask=15, data=0):
        yield {}  # Local issue to the single-outstanding bridge.
        word = addr & ~3
        if op == "W":
            # Once a channel transfers, stop presenting even its payload.
            aw = dict(awvalid=1, awaddr=word)
            w = dict(wvalid=1, wdata=data, wstrb=mask)
            while aw or w:
                pins = yield aw | w
                if pins["awready"]:
                    aw = {}
                if pins["wready"]:
                    w = {}
            while True:
                pins = yield dict(bready=1)
                if pins["bvalid"]:
                    return pins["bresp"], 0

        if word == self.clear and mask != 15:
            yield {}  # Local rejection protects the read-clear register.
            return 2, 0
        while True:
            pins = yield dict(arvalid=1, araddr=word, arprot=4 if op == "F" else 0)
            if pins["arready"]:
                break
        while True:
            pins = yield dict(rready=1)
            if pins["rvalid"]:
                return pins["rresp"], pins["rdata"]

    def _run(self):
        regs = [0] * 32
        pc, order = BASE, 0
        while True:
            error, insn = yield from self._transfer("F", pc)
            if error:
                fault, insn = 4, 0
                break
            yield {}  # Decode
            yield {}  # Execute
            op, rd = insn & 127, insn >> 7 & 31
            f3, f7 = insn >> 12 & 7, insn >> 25
            a, b = regs[insn >> 15 & 31], regs[insn >> 20 & 31]
            imm = signed(insn >> 20, 12)
            target = (pc + 4) & MASK
            value = write = memory = None
            unsupported = f"unsupported instruction {insn:#010x} at {pc:#010x}"

            if op == 0x37:
                value = insn & 0xFFFFF000
            elif op in (0x13, 0x33):
                result = alu(f3, f7, op == 0x13, a, imm & MASK if op == 0x13 else b)
                if result is None:
                    raise ValueError(unsupported)
                value = result[1]
            elif op == 0x63 and f3 not in (2, 3):
                take = (a == b, a != b, False, False, signed(a) < signed(b),
                        signed(a) >= signed(b), a < b, a >= b)[f3]
                if take:
                    offset = (insn >> 31) << 12 | (rd & 1) << 11 | (f7 & 63) << 5 | (rd & 30)
                    target = (pc + signed(offset, 13)) & MASK
            elif op == 0x6F:
                offset = ((insn >> 31) << 20 | (insn & 0xFF000) |
                          (insn >> 20 & 1) << 11 | (insn >> 21 & 1023) << 1)
                value, target = target, (pc + signed(offset, 21)) & MASK
            elif op == 0x67 and f3 == 0:
                value, target = target, (a + imm) & 0xFFFFFFFE
            elif op in (0x03, 0x23):
                load = op == 0x03
                if f3 not in ((0, 1, 2, 4, 5) if load else (0, 1, 2)):
                    raise ValueError(unsupported)
                addr = (a + (imm if load else signed(f7 << 5 | rd, 12))) & MASK
                width = 1 << (f3 & 3)
                if addr % width:
                    fault = 3
                    break
                lane = addr % 4
                mask = ((1 << width) - 1) << lane
                bits = width * 8
                active = (1 << bits) - 1
                data = (b & active) << (8 * lane)
                direction = "R" if load else "W"
                error, word = yield from self._transfer(direction, addr, mask, data)
                if error:
                    fault = 5
                    break
                if load:
                    payload = word >> (8 * lane) & active
                    value = signed(payload, bits) if f3 < 4 else payload
                    data = payload << (8 * lane)
                memory = direction, addr, mask, data
            else:
                raise ValueError(unsupported)

            if target % 4:
                fault = 2
                break
            if rd and value is not None:
                write = rd, value & MASK
            record = retirement(Commit(order, pc, insn, target, write, memory))
            yield {pin: record[pin] for pin in cpu.OUTPUTS if pin in record}
            if write:
                regs[rd] = write[1]
            pc, order = target, order + 1

        while True:
            yield dict(pc=pc, insn=insn, fault=fault)
