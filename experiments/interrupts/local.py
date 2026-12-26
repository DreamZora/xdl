"""Hand-scheduled interrupts and split-port stalls on IrqCore32.

Each case fixes the request, event and writeback sequence independently of
the instruction interpreter. Pins tagged 'before' include line changes since
the last edge. A pending input alone does not imply a saved interrupt.
"""
from ..machine.local import EXTRA as TRAPS, HANDLER, LOAD, MRET, RESET as POWER, STORE, wb
from ..rv32.contract import BASE
from ..rv32.core import oracle

INPUTS = dict(oracle.INPUTS, msip=1, mtip=1, meip=1)
EXTRA = dict(TRAPS, mie=32, mip=32, interrupt=1)
OUTPUTS = oracle.OUTPUTS | EXTRA
GRAPH = {"IrqCore32": dict(oracle.CHILDREN, csr="IrqCsr"), "IrqCsr": {},
         **{name: {} for name in oracle.CHILDREN.values()}}

RESET = POWER | {"mie": 0}
EXT, SW, TIMER = 0x800, 8, 0x80
ALL = EXT | SW | TIMER
PC = BASE + 20
NEXT = PC + 4
READ = 0x34402373   # csrrs x6,mip,x0
START = 0x30045073  # csrwi mstatus,8
ADDI = 0x00128313   # addi x6,x5,1


def irq(pc):
    return dict(interrupt=1, trap=1, pc=pc)


class Schedule:
    def __init__(self):
        self.rows = []
        self.lines = 0
        self.state = RESET
        self.visible = {}  # Unchecked before the first reset.

    def edge(self, after=None, *, lines=None, before=None, changes=None, **signals):
        if lines is not None:
            self.lines = lines
        pins = dict.fromkeys(INPUTS, 0) | signals
        for name, mask in (("meip", EXT), ("msip", SW), ("mtip", TIMER)):
            pins[name] = int(bool(self.lines & mask))

        def view(activity):
            return dict.fromkeys(OUTPUTS, 0) | self.state | activity | {"mip": self.lines}

        pre = view(self.visible if before is None else before)
        if pins["rst"]:
            self.state = RESET
            after = oracle.request(BASE, fetch=1)
        elif changes:
            self.state = self.state | changes
        if after is not None:
            self.visible = after
        self.rows.append((pins, view(self.visible), pre))

    def execute(self, word, result, *, lines=None):
        self.edge(oracle.RESPONSE, req_ready=1)
        self.edge({}, rsp_valid=1, rdata=word)
        self.edge({}, lines=lines)
        self.edge(result)

    def fetch(self, target, **changes):
        self.edge(oracle.request(target, fetch=1), changes=changes)

    def setup(self, lines=0):
        self.edge(rst=1, lines=lines)
        self.execute(0x30585073, wb(BASE, 0x30585073, csr_write=1))  # csrwi mtvec,16
        self.fetch(BASE+4, mtvec=HANDLER)
        self.execute(0xFFF00293, wb(BASE+4, 0xFFF00293, 5, 0xffffffff))
        self.fetch(BASE+8)
        self.execute(0x30429073, wb(BASE+8, 0x30429073, csr_write=1))  # csrw mie,x5
        self.fetch(BASE+12, mie=ALL)
        self.execute(0x05500293, wb(BASE+12, 0x05500293, 5, 0x55))
        self.fetch(BASE+16)

    def enabled(self):
        self.setup()
        self.execute(START, wb(BASE+16, START, csr_write=1))
        self.fetch(PC, mstatus=0x1808)

    def enter(self, pc, number, **pins):
        self.edge(oracle.request(HANDLER, fetch=1), **pins,
                  changes=dict(mepc=pc, mcause=0x80000000 | number, mtval=0, mstatus=0x1880))

    def returning(self, vector, pc, lines, *, again=False):
        self.execute(MRET, wb(vector, MRET, next_pc=pc), lines=lines)
        self.edge(irq(pc) if again else oracle.request(pc, fetch=1), changes=dict(mstatus=0x1888))

    def resumed(self, pc, value=0x56):
        self.execute(ADDI, wb(pc, ADDI, 6, value))
        self.fetch(pc+4)

    def priority(self):
        # All three are pending throughout. Read back the implemented bits
        # after writing -1 to mie. A write of zero to mip leaves the lines set.
        self.setup(ALL)
        self.execute(0x30402373, wb(BASE+16, 0x30402373, 6, ALL, csr_read=1))
        self.fetch(PC)
        self.execute(0x34405373, wb(PC, 0x34405373, 6, ALL, csr_read=1, csr_write=1))
        self.fetch(NEXT)
        self.execute(START, wb(NEXT, START, csr_write=1))
        pc = NEXT+4
        self.edge(irq(pc), changes=dict(mstatus=0x1808))
        # Leave the external level asserted across the first MRET.
        for number, remaining in ((11, ALL), (11, SW | TIMER), (3, TIMER), (7, 0)):
            self.enter(pc, number)
            self.returning(HANDLER, pc, remaining, again=bool(remaining))
        self.resumed(pc)

    def masking(self):
        self.enabled()
        # Disable all sources as they arrive. Enable only software, even
        # though the higher-priority external line is still pending.
        self.execute(0x30405073, wb(PC, 0x30405073, csr_write=1), lines=ALL)
        self.fetch(NEXT, mie=0)
        self.execute(0x30445373, wb(NEXT, 0x30445373, 6, 0, csr_read=1, csr_write=1))
        self.edge(irq(NEXT+4), changes=dict(mie=SW))
        self.enter(NEXT+4, 3)
        self.returning(HANDLER, NEXT+4, EXT | TIMER)
        self.resumed(NEXT+4)

    def live_read(self):
        self.setup()
        self.execute(READ, wb(BASE+16, READ, 6, 0, csr_read=1))
        # The pending line rises between execute and writeback.
        self.edge(oracle.request(PC, fetch=1), lines=EXT,
                  before=wb(BASE+16, READ, 6, EXT, csr_read=1))
        self.execute(0x00130393, wb(PC, 0x00130393, 7, EXT+1), lines=0)
        self.fetch(NEXT)

    def fresh(self, reset):
        self.enabled()
        # A line rising at a fresh boundary replaces an unaccepted offer.
        if reset:
            self.edge(rst=1, req_ready=1, lines=EXT, before=irq(PC))
            self.resumed(BASE, 1)
        else:
            self.enter(PC, 7, req_ready=1, lines=TIMER, before=irq(PC))
            self.returning(HANDLER, PC, 0)
            self.resumed(PC)

    def wait(self, kind, result):
        self.enabled()
        word = {"fetch": 0, "load": LOAD, "store": STORE}[kind]
        if kind == "load":
            self.execute(LOAD, oracle.request(7, mask=8))
        elif kind == "store":
            self.execute(STORE, oracle.request(6, write=1, value=0x550000, mask=12))
        # A stalled request must remain valid even if a line asserts before
        # acceptance. The store gets its interrupt while awaiting a reply.
        self.edge()
        self.edge(lines=0 if kind == "store" else EXT)
        self.edge(oracle.RESPONSE, req_ready=1)
        self.edge(lines=EXT, rsp_error=1, rdata=0xffffffff)
        self.edge(lines=0 if result == "pulse" else EXT)
        if result == "reset":
            self.edge(rst=1, rsp_valid=1, rsp_error=1)
            self.resumed(BASE, 1)
            return
        if result == "fault":
            self.edge(dict(trap=1, pc=PC, insn=word), rsp_valid=1, rsp_error=1, rdata=0xfedcba98)
            cause, value = {"fetch": (1, PC), "load": (5, 7), "store": (7, 6)}[kind]
            self.fetch(HANDLER, mcause=cause, mtval=value, mepc=PC, mstatus=0x1880)
            # Skip the failed instruction. The still asserted line interrupts
            # the new target at MRET, before its first fetch.
            self.execute(0x341E53F3, wb(HANDLER, 0x341E53F3, 7, PC, csr_read=1, csr_write=1))
            self.fetch(HANDLER+4, mepc=28)
            self.returning(HANDLER+4, 28, EXT, again=True)
            self.enter(28, 11)
            self.returning(HANDLER, 28, 0)
            self.resumed(28)
            return
        if kind == "fetch":
            self.edge({}, rsp_valid=1, rdata=ADDI)
            self.edge({})
            self.edge(wb(PC, ADDI, 6, 0x56))
        elif kind == "load":
            self.edge(wb(PC, LOAD, 5, 0xe7, mem_addr=7, rmask=8, mem_data=0xe7000000),
                      rsp_valid=1, rdata=0xe7c0ffee)
        else:
            self.edge(wb(PC, STORE, mem_addr=6, wmask=12, mem_data=0x550000), rsp_valid=1)
        if result == "pulse":
            self.fetch(NEXT)
        else:
            self.edge(irq(NEXT))
            self.enter(NEXT, 11)
            self.returning(HANDLER, NEXT, 0)
        self.resumed(NEXT, 0xe8 if kind == "load" else 0x56)


def suite():
    schedule = Schedule()
    cases = {}

    def run(name, action, *args):
        first = len(schedule.rows) + 1
        action(*args)
        cases[name] = dict(first=first, last=len(schedule.rows))

    run("priority", schedule.priority)
    run("masking", schedule.masking)
    run("live_read", schedule.live_read)
    run("fresh", schedule.fresh, False)
    run("reset_entry", schedule.fresh, True)
    for kind in ("fetch", "load", "store"):
        for result in ("success", "fault", "pulse", "reset"):
            run(f"{kind}_{result}", schedule.wait, kind, result)
    return schedule.rows, cases
