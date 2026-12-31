"""R6b.2 hand-scheduled pins. No CPU, disassembler or DUT drives the calendar."""
from ...interrupts.local import INPUTS, OUTPUTS
from ...machine.local import wb
from ...rv32.contract import BASE

CHILDREN = dict(dec="Decode32", imm="Imm32", regs="RegFile", alu="Alu32", lane="Lane32", csr="IrqCsr")
GRAPH = {"PipeCore32": CHILDREN, **{v: {} for v in CHILDREN.values()}}
SOURCES = [f"examples/rv32/{name}.xum" for name in GRAPH]
QUIET = dict.fromkeys(OUTPUTS, 0) | dict(mstatus=0x1800, mtvec=BASE)
RX, TX = 0x1004, 0x1000
FENCE = 0x0FF0000F
PROGRAM = (0x00001537, 0x00500293, 0x00528333, 0x00630463, 0x00452003,
           0x008003EF, 0x00652023, 0x00452403, 0x006404B3, 0x00952023)
LANES = (0x00001537, 0x00000297, 0x00D283E7, 0x00452003, 0x40728433,
         0x00841463, 0x008003A3, 0x00700483, 0x00901323, 0x00601583,
         0x00059463, 0x00952023, FENCE)


def fetch(offset):
    return dict(req_valid=1, fetch=1, addr=BASE+offset, size_code=2, strb=15)


class Calendar:
    """Drive explicit pre-edge records, in absolute order, with all IRQs low."""
    def __init__(self):
        self.edges = []
        self.edge({}, rst=1)

    def edge(self, activity, **pins):
        self.edges.append((dict.fromkeys(INPUTS, 0) | pins, QUIET | activity))

    def transfer(self, offer, word, *, retire=None, stall=0, wait=0, error=0):
        # The old instruction retires once even if the younger offer stalls.
        for i in range(stall+1):
            self.edge(offer | (retire if retire and i == 0 else {}), req_ready=int(i == stall))
        for i in range(wait):
            self.edge(dict(rsp_ready=1), rsp_error=int(i % 2 == 0), rdata=0xFFFFFFFF-i)
        self.edge(dict(rsp_ready=1), rsp_valid=1, rdata=word, rsp_error=error)

    def code(self, offset, word, **timing):
        self.transfer(fetch(offset), word, **timing)

    def access(self, record, word, **timing):
        mask = record.get("rmask") or record["wmask"]
        data = record["mem_data"] if "wmask" in record else 0
        self.transfer(dict(req_valid=1, addr=record["mem_addr"], write_en=int("wmask" in record),
                           size_code={8: 0, 12: 1, 15: 2}[mask], strb=mask, wdata=data),
                      word, **timing)
        self.edge(record)

    def rows(self, last):
        # No asynchronous source changes (mip=0) and no output on these paths
        # depends on a combinational ready or response. The next pre-edge pins
        # are therefore also the current post-edge pins.
        following = [o for _, o in self.edges[1:]] + [QUIET | fetch(last)]
        return [(i, post, pre) for (i, pre), post in zip(self.edges, following, strict=True)]


def dependencies(*, memory_wait=0, stalled=False, error=False):
    """Same program and two device effects as R6b.1. Two fetches are wasted."""
    c = Calendar()
    c.code(0, PROGRAM[0], stall=2 if stalled else 0)
    c.code(4, PROGRAM[1], retire=wb(BASE, PROGRAM[0], 10, TX))
    c.code(8, PROGRAM[2], retire=wb(BASE+4, PROGRAM[1], 5, 5),
           stall=3 if stalled else 0, wait=2 if stalled else 0)
    c.code(12, PROGRAM[3], retire=wb(BASE+8, PROGRAM[2], 6, 10))
    c.code(16, PROGRAM[4], retire=wb(BASE+12, PROGRAM[3], next_pc=BASE+20),
           stall=2 if stalled else 0, wait=5 if stalled else 0, error=int(error))
    c.code(20, PROGRAM[5])
    c.code(24, PROGRAM[6], retire=wb(BASE+20, PROGRAM[5], 7, BASE+24, next_pc=BASE+28),
           wait=4 if stalled else 0, error=int(error))
    c.code(28, PROGRAM[7])
    c.access(wb(BASE+28, PROGRAM[7], 8, 0x5A, mem_addr=RX, rmask=15, mem_data=0x5A),
             0x5A, stall=memory_wait, wait=memory_wait)
    c.code(32, PROGRAM[8])
    c.code(36, PROGRAM[9], retire=wb(BASE+32, PROGRAM[8], 9, 0x64))
    c.access(wb(BASE+36, PROGRAM[9], mem_addr=TX, wmask=15, mem_data=0x64),
             0, stall=memory_wait, wait=memory_wait)
    return c.rows(40)


def indirect(error=False):
    """JALR target = (BASE+4+13)&~1. The link feeds a negative store/load chain."""
    c = Calendar()
    c.code(0, LANES[0])
    c.code(4, LANES[1], retire=wb(BASE, LANES[0], 10, TX))
    c.code(8, LANES[2], retire=wb(BASE+4, LANES[1], 5, BASE+4))
    c.code(12, LANES[3], retire=wb(BASE+8, LANES[2], 7, BASE+12, next_pc=BASE+16),
           stall=3, wait=3, error=int(error))
    c.code(16, LANES[4])
    c.code(20, LANES[5], retire=wb(BASE+16, LANES[4], 8, 0xFFFFFFF8))
    c.code(24, LANES[6], retire=wb(BASE+20, LANES[5]), stall=2)
    # Scratch word at 4 starts at 0x11c0ffee. Writes replace enabled lanes only.
    c.access(wb(BASE+24, LANES[6], mem_addr=7, wmask=8, mem_data=0xF8000000),
             0xDEADBEEF, stall=3, wait=1)
    c.code(28, LANES[7])
    c.access(wb(BASE+28, LANES[7], 9, 0xFFFFFFF8, mem_addr=7, rmask=8, mem_data=0xF8000000),
             0xF8C0FFEE, stall=1, wait=2)
    c.code(32, LANES[8])
    c.access(wb(BASE+32, LANES[8], mem_addr=6, wmask=12, mem_data=0xFFF80000),
             0xFFFFFFFF, wait=2)
    c.code(36, LANES[9])
    c.access(wb(BASE+36, LANES[9], 11, 0xFFFFFFF8, mem_addr=6, rmask=12, mem_data=0xFFF80000),
             0xFFF8FFEE, stall=2, wait=1)
    c.code(40, LANES[10])
    c.code(44, LANES[11], retire=wb(BASE+40, LANES[10], next_pc=BASE+48), wait=1)
    c.code(48, LANES[12])
    c.edge(wb(BASE+48, FENCE))
    return c.rows(52)


def boundaries():
    """Both PC and PC+4 must be in the ROM, even for an actual non-ROM fetch."""
    c = Calendar()
    c.code(0, 0x3F8000EF)  # jal x1,+1016
    c.code(4, 0x00402003, retire=wb(BASE, 0x3F8000EF, 1, BASE+4, next_pc=BASE+1016))
    c.code(1016, 0x00808113)  # addi x2,x1,8
    c.code(1020, 0xFFF10193, retire=wb(BASE+1016, 0x00808113, 2, BASE+12))
    c.edge(wb(BASE+1020, 0xFFF10193, 3, BASE+11))
    c.code(1024, 0xFF118267)  # jalr x4,-15(x3)
    c.edge(wb(BASE+1024, 0xFF118267, 4, BASE+1028, next_pc=BASE-4))
    c.code(-4, 0x00110067)  # jalr x0,1(x2)
    c.edge(wb(BASE-4, 0x00110067, next_pc=BASE+12))
    c.code(12, 0x004002EF)  # jal x5,+4, the sequential offer remains useful
    c.code(16, 0xFFF28313, retire=wb(BASE+12, 0x004002EF, 5, BASE+16))
    c.code(20, FENCE, retire=wb(BASE+16, 0xFFF28313, 6, BASE+15))
    c.edge(wb(BASE+20, FENCE))
    return c.rows(24)


def suite():
    return dict(paired=dependencies(memory_wait=2), fast=dependencies(),
                stalled=dependencies(memory_wait=3, stalled=True),
                error=dependencies(memory_wait=3, stalled=True, error=True),
                indirect=indirect(), indirect_error=indirect(error=True), boundaries=boundaries())
