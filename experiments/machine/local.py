"""Hand-scheduled local-port stalls, precise traps and synchronous cancellation.

The test target supplies words directly. Neither the SoC instruction interpreter
nor the firmware image determines the expected register or bus observations.
"""
from ..rv32.contract import BASE
from ..rv32.core import oracle

INPUTS = oracle.INPUTS
EXTRA = dict(trap=1, csr_read=1, csr_write=1, mstatus=32, mtvec=32, mscratch=32,
             mepc=32, mcause=32, mtval=32)
OUTPUTS = oracle.OUTPUTS | EXTRA
GRAPH = {"MachineCore32": dict(oracle.CHILDREN, csr="MachineCsr"), "MachineCsr": {},
         **{name: {} for name in oracle.CHILDREN.values()}}

RESET = dict(mstatus=0x1800, mtvec=BASE, mepc=0, mcause=0, mtval=0, mscratch=0)
PC = BASE + 12
HANDLER = 16
RESUME = 28
LOAD = 0x00704283   # lbu x5,7(x0)
STORE = 0x00501323  # sh x5,6(x0)
MRET = 0x30200073


def wb(pc, word, rd=0, value=0, **fields):
    return dict(retire=1, pc=pc, insn=word, next_pc=pc + 4, rd_we=int(rd != 0),
                rd=rd, rd_data=value) | fields


class Schedule:
    def __init__(self):
        self.rows = []
        self.state = RESET
        self.visible = dict.fromkeys(OUTPUTS, 0)  # First pre-reset slot is packed but unchecked.

    def edge(self, after=None, **signals):
        # A stalled cycle holds every output, including all observation ports.
        pins = dict.fromkeys(INPUTS, 0) | signals
        if pins["rst"]:
            self.state = RESET
            after = oracle.request(BASE, fetch=1)
        following = self.visible if after is None else dict.fromkeys(OUTPUTS, 0) | self.state | after
        self.rows.append((pins, following, self.visible))
        self.visible = following

    def issue(self):
        self.edge(req_ready=1, after=oracle.RESPONSE)

    def delays(self):
        # Two cycles of backpressure. After acceptance delay the response and
        # vary its invalid payload, including a spurious error on the last wait.
        self.edge()
        self.edge()
        self.issue()
        self.edge(rsp_error=1, rdata=0xFFFFFFFF)
        self.edge(rdata=MRET)
        self.edge(rsp_error=1, rdata=0x00000073)

    def execute(self, word, after):
        self.issue()
        self.edge({}, rsp_valid=1, rdata=word)
        self.edge({})
        self.edge(after)

    def next_fetch(self, target, **changes):
        self.state = self.state | changes
        self.edge(oracle.request(target, fetch=1))

    def scenario(self, kind, cancel):
        self.edge(rst=1)
        self.execute(0x05500293, wb(BASE, 0x05500293, 5, 0x55))  # addi x5,x0,85
        self.next_fetch(BASE + 4)
        self.execute(0x30585073, wb(BASE + 4, 0x30585073, csr_write=1))  # csrwi mtvec,16
        self.next_fetch(BASE + 8, mtvec=HANDLER)
        self.execute(0x30045073, wb(BASE + 8, 0x30045073, csr_write=1))  # csrwi mstatus,8
        if cancel == "csr":
            self.edge(rst=1)
            return
        self.next_fetch(PC, mstatus=0x1808)

        if kind == "fetch":
            cause, value, word = 1, PC, 0
        elif kind == "store":
            cause, value, word = 7, 6, STORE
            self.execute(word, oracle.request(6, write=1, value=0x550000, mask=12))
        else:
            cause, value, word = 5, 7, LOAD
            self.execute(word, oracle.request(7, mask=8))

        if cancel == "request":
            self.edge(rst=1, req_ready=1)
            return
        self.delays()
        if cancel == "pending":
            self.edge(rst=1)
            return
        if kind == "success":
            self.edge(wb(PC, LOAD, 5, 0xE7, mem_addr=7, rmask=8, mem_data=0xE7000000),
                      rsp_valid=1, rdata=0xE7C0FFEE)
            self.next_fetch(PC + 4)
            return

        self.edge(dict(trap=1, pc=PC, insn=word), rsp_valid=1, rsp_error=1,
                  rdata=0xDEADBEEF, rst=int(cancel == "error"))
        if cancel == "error":
            return
        if cancel == "entry":
            self.edge(rst=1)
            return
        self.next_fetch(HANDLER, mstatus=0x1880, mepc=PC, mcause=cause, mtval=value)
        # csrrwi x7,mepc,28 must return the fault PC, not the instruction after it.
        self.execute(0x341E53F3, wb(HANDLER, 0x341E53F3, 7, PC, csr_read=1, csr_write=1))
        self.next_fetch(HANDLER + 4, mepc=RESUME)
        self.execute(MRET, wb(HANDLER + 4, MRET, next_pc=RESUME))
        if cancel == "mret":
            self.edge(rst=1)
            return
        self.next_fetch(RESUME, mstatus=0x1888)
        # addi x6,x5,1 exposes a spurious write to x5 by the failed LBU.
        self.execute(0x00128313, wb(RESUME, 0x00128313, 6, 0x56))
        self.next_fetch(RESUME + 4)


def suite():
    schedule = Schedule()
    cases = {}
    for kind, cancel in (
        ("fetch", ""), ("load", ""), ("store", ""), ("success", ""),
        ("store", "request"), ("load", "pending"),
        ("fetch", "error"), ("load", "error"), ("store", "error"),
        ("load", "entry"), ("load", "csr"), ("load", "mret"),
    ):
        start = len(schedule.rows) + 1
        schedule.scenario(kind, cancel)
        if cancel:
            # Restart immediately, with x5 reset and no stale trap or response.
            schedule.execute(0x00128313, wb(BASE, 0x00128313, 6, 1))
            schedule.next_fetch(BASE + 4)
        label = f"{kind}_reset_{cancel}" if cancel else kind
        cases[label] = dict(first=start, last=len(schedule.rows))
    return schedule.rows, cases
