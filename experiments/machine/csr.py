"""Independent architectural register file for the R6a.1 CSR leaf."""
from itertools import product

INPUTS = dict(rst=1, insn=32, src=32, commit=1, enter=1, trap_pc=32, trap_cause=32, trap_value=32)
OUTPUTS = dict(csr_op=1, legal=1, is_mret=1, old_value=32, csr_read=1, csr_write=1,
               mstatus=32, mtvec=32, mscratch=32, mepc=32, mcause=32, mtval=32)
GRAPH = {"MachineCsr": {}}
IDLE = dict.fromkeys(INPUTS, 0)
MRET = 0x30200073
RESET = dict(mstatus=0x1800, mtvec=0x80000000, mscratch=0, mepc=0, mcause=0, mtval=0)
REGISTERS = {0x300: "mstatus", 0x305: "mtvec", 0x340: "mscratch", 0x341: "mepc",
             0x342: "mcause", 0x343: "mtval", 0xf14: "mhartid"}


def encode(index, f3, rs1, rd):
    return index << 20 | rs1 << 15 | f3 << 12 | rd << 7 | 0x73


class Model:
    def __init__(self):
        self.regs = RESET.copy()

    def outputs(self, pins):
        word = pins["insn"]
        op, rd, source = word >> 12 & 7, word >> 7 & 31, word >> 15 & 31
        name = REGISTERS.get(word >> 20)
        csr = (word & 127) == 0x73 and op in (1, 2, 3, 5, 6, 7)
        read = op not in (1, 5) or rd != 0
        write = op in (1, 5) or source != 0
        legal = csr and name is not None and not (name == "mhartid" and write)
        active = legal and pins["commit"] and not pins["enter"]
        return dict(**self.regs, csr_op=int(csr), legal=int(legal), is_mret=int(word == MRET),
                    old_value=self.regs.get(name, 0) if legal else 0,
                    csr_read=int(active and read), csr_write=int(active and write))

    def step(self, pins):
        old = self.outputs(pins)
        if pins["rst"]:
            self.regs = RESET.copy()
        elif pins["enter"]:
            self.regs.update(mstatus=0x1880 if old["mstatus"] & 8 else 0x1800,
                             mepc=pins["trap_pc"] & ~3, mcause=pins["trap_cause"],
                             mtval=pins["trap_value"])
        elif old["is_mret"] and pins["commit"]:
            self.regs["mstatus"] = 0x1888 if old["mstatus"] & 128 else 0x1880
        elif old["csr_write"]:
            word = pins["insn"]
            f3, source = word >> 12 & 7, word >> 15 & 31
            operand = source if f3 >= 5 else (pins["src"] if source else 0)
            name = REGISTERS[word >> 20]
            value = self.regs[name]
            if f3 in (1, 5):
                value = operand
            elif f3 in (2, 6):
                value |= operand
            else:
                value &= ~operand
            if name in ("mepc", "mtvec"):
                value &= ~3
            elif name == "mstatus":
                value = 0x1800 | (value & 0x88)
            self.regs[name] = value
        return pins, self.outputs(pins), old


def suite():
    model, rows = Model(), []

    def tick(**changes):
        rows.append(model.step(IDLE | changes))

    tick(rst=1)
    # Exercise a delayed CSRRW, entry vs write, return vs entry and reset.
    trap = dict(enter=1, trap_pc=0x800000a3, trap_cause=7, trap_value=0xdeadbeef)
    enable = encode(0x300, 5, 8, 0)
    tick(insn=enable)
    tick(insn=enable, commit=1)
    tick(insn=encode(0x340, 1, 2, 5), src=9, commit=1, **trap)
    tick(insn=MRET)
    tick(insn=MRET, commit=1)
    tick(insn=MRET, commit=1, **trap)
    tick(insn=MRET, commit=1, **trap)
    tick(insn=MRET, commit=1)
    tick(insn=enable, commit=1, rst=1, **trap)
    for index in REGISTERS:
        tick(insn=encode(index, 1, 7, 0), src=0xffffffff, commit=1, **trap)
    tick(insn=enable, commit=1, rst=1)

    # All six forms, x0 and nonzero destination, zero *value* in nonzero
    # source register, nonzero source and unknown/read-only addresses.
    addresses = (*REGISTERS, 0x304, 0x344, 0x7c0, 0xfff)
    for index, f3, rd in product(addresses, (1, 2, 3, 5, 6, 7), (0, 15)):
        for source, data in ((0, 0xdeadbeef), (3, 0), (31, 0x876543ab)):
            tick(insn=encode(index, f3, source, rd), src=data, commit=1)
    for word in (0x73, 0x100073, MRET ^ 0x80, MRET ^ 0x8000, MRET ^ 0x100000,
                 encode(0x340, 4, 1, 2), encode(0x340, 1, 1, 2) ^ 0x60):
        tick(insn=word, src=0xaaaabbbb, commit=1)
    tick(rst=1)
    return rows, dict(reads=sum(old["csr_read"] for _, _, old in rows),
                      writes=sum(old["csr_write"] for _, _, old in rows),
                      illegal=sum(old["csr_op"] - old["legal"] for _, _, old in rows),
                      entries=sum(p["enter"] and not p["rst"] for p, _, _ in rows),
                      returns=sum(old["is_mret"] and p["commit"] and not p["enter"]
                                  for p, _, old in rows))


def sweep():
    """A write and a non-writing read at each possible CSR number."""
    model = Model()
    rows = [model.step(IDLE | dict(rst=1))]
    for address in range(4096):
        for op, source in ((1, 5), (2, 0)):
            pins = dict(insn=encode(address, op, source, 3), commit=1, src=0xaaaa5555)
            rows.append(model.step(IDLE | pins))
    return rows
