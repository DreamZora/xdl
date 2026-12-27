"""Hand-scheduled precise traps for PipeCore32. No instruction or cycle model here."""
from ...interrupts.local import ALL, BASE, EXT, HANDLER, INPUTS, LOAD, MRET, OUTPUTS, RESET, START, STORE, SW, TIMER

PC = BASE+16
NEXT = PC+4
ADDI = 0x03100313               # addi x6,x0,49
JAL = 0x0080036F                # jal x6,8
MIP = 0x34402373                # csrrs x6,mip,x0
WRONG = 0x00502023              # sw x5,0(x0)
R = dict(rsp_ready=1)
EMPTY = dict.fromkeys(OUTPUTS, 0)
LOAD_REQ = dict(req_valid=1, addr=7, size_code=0, strb=8)


def store_req(value):
    return dict(req_valid=1, write_en=1, addr=6, size_code=1, strb=12, wdata=value << 16)


def fetch(addr):
    return dict(req_valid=1, fetch=1, addr=addr, size_code=2, strb=15)


def retire(pc, word, rd=0, value=0, *, target=None, **fields):
    return dict(retire=1, pc=pc, insn=word, next_pc=pc+4 if target is None else target,
                rd_we=int(rd != 0), rd=rd, rd_data=value, **fields)


def irq(pc):
    return dict(trap=1, interrupt=1, pc=pc)


def saved(pc, cause, value=0):
    return dict(mstatus=0x1880, mepc=pc, mcause=cause, mtval=value)


class Plan:
    """Each edge has an explicit next observation and optional live line changes."""

    def __init__(self):
        self.rows = []
        self.start = {}
        self.state = RESET
        self.visible = EMPTY

    def edge(self, after, *, lines=0, before=None, changes=None, **signals):
        pins = dict.fromkeys(INPUTS, 0) | signals
        pins.update(msip=int(bool(lines & SW)), mtip=int(bool(lines & TIMER)),
                    meip=int(bool(lines & EXT)))
        old = self.visible if before is None else EMPTY | self.state | before
        if pins["rst"]:
            self.state = RESET
        self.state = self.state | (changes or {})
        self.visible = EMPTY | self.state | after | dict(mip=lines)
        self.rows.append((pins, self.visible, old | dict(mip=lines)))

    def accept(self, *, lines=0):
        self.edge(R, req_ready=1, lines=lines)

    def reply(self, word, after, *, lines=0, error=0, before=None):
        self.edge(after, rsp_valid=1, rdata=word, rsp_error=error, lines=lines, before=before)

    def begin(self, name):
        if name in self.start:
            raise ValueError(name)
        self.start[name] = len(self.rows)+1
        self.edge(fetch(BASE), rst=1)
        # Set direct mtvec=16. Enable all three sources by writing -1 from x5.
        self.accept()
        self.reply(0x30585073, retire(BASE, 0x30585073, csr_write=1))
        self.edge(fetch(BASE+4), changes=dict(mtvec=HANDLER))
        self.accept()
        self.reply(0xFFF00293, retire(BASE+4, 0xFFF00293, 5, 0xFFFFFFFF) | fetch(BASE+8))
        self.accept()
        self.reply(0x30429073, retire(BASE+8, 0x30429073, csr_write=1))
        self.edge(fetch(BASE+12), changes=dict(mie=ALL))
        self.accept()
        self.reply(START, retire(BASE+12, START, csr_write=1))
        self.edge(fetch(PC), changes=dict(mstatus=0x1808))

    def mret(self, pc, lines=0):
        self.accept(lines=lines)
        self.reply(MRET, retire(HANDLER, MRET, target=pc), lines=lines)
        self.edge(irq(pc) if lines else fetch(pc), changes=dict(mstatus=0x1888), lines=lines)

    def read_csr(self, pc, word, value):
        self.accept()
        self.reply(word, retire(pc, word, 6, value, csr_read=1))
        self.edge(fetch(pc+4))

    def simultaneous(self):
        self.begin("irq_and_response")
        self.accept()
        self.reply(ADDI, retire(PC, ADDI, 6, 49) | fetch(NEXT))
        self.accept()
        # The forwarded fetch already has its response. An interrupt at this
        # boundary discards the response AND its access error.
        self.edge(fetch(HANDLER), lines=ALL, before=R | irq(NEXT),
                  changes=saved(NEXT, 0x8000000B), rsp_valid=1, rsp_error=1, rdata=WRONG)
        for lines, code in [(ALL, 11), (SW | TIMER, 3), (TIMER, 7)]:
            self.mret(NEXT, lines)
            self.edge(fetch(HANDLER), changes=saved(NEXT, 0x80000000 | code), lines=lines)
        self.mret(NEXT)
        self.read_csr(NEXT, 0x34202373, 0x80000007)  # mcause
        self.read_csr(NEXT+4, 0x34102373, NEXT)     # mepc

    def redirected(self):
        self.begin("stalled_redirect")
        self.accept()
        target = PC+8
        self.reply(JAL, retire(PC, JAL, 6, NEXT, target=target) | fetch(NEXT))
        self.edge(fetch(NEXT))  # Retire despite backpressure.
        self.edge(fetch(NEXT), before=irq(target) | fetch(NEXT), lines=SW,
                  changes=saved(target, 0x80000003))
        self.edge(fetch(NEXT), lines=EXT)
        self.accept(lines=EXT)
        self.edge(R, rsp_error=1, rdata=ADDI)
        self.reply(WRONG, fetch(HANDLER))
        self.mret(target)
        self.accept()
        word = 0x00030393  # addi x7,x6,0. The link write must survive the flush.
        self.reply(word, retire(target, word, 7, NEXT) | fetch(target+4))
        self.accept()
        self.reply(MIP, retire(target+4, MIP, 6, 0, csr_read=1))
        self.edge(fetch(target+8))

    def memory(self):
        self.begin("fetch_and_data_stalls")
        self.edge(fetch(PC))
        self.edge(fetch(PC), lines=SW)  # A pulse after the boundary is not latched.
        self.accept()
        self.edge(R, lines=TIMER, rsp_error=1, rdata=WRONG)
        self.reply(LOAD, LOAD_REQ)
        self.edge(LOAD_REQ, lines=EXT)
        self.accept(lines=EXT)
        self.edge(R, rsp_error=1, rdata=0xFFFFFFFF, lines=EXT)
        self.reply(0xC3D4E5F6, retire(PC, LOAD, 5, 0xC3, mem_addr=7, rmask=8,
                                      mem_data=0xC3000000), lines=EXT)
        self.edge(irq(NEXT), lines=EXT)
        self.edge(fetch(HANDLER), lines=EXT, changes=saved(NEXT, 0x8000000B))
        self.mret(NEXT)
        self.accept()
        self.reply(STORE, store_req(0xC3))
        self.accept()
        self.reply(0, retire(NEXT, STORE, mem_addr=6, wmask=12, mem_data=0xC30000), lines=TIMER)
        self.edge(fetch(NEXT+4))  # Timer disappeared before the boundary.

    def live(self):
        self.begin("csr_live_and_mask")
        self.accept()
        self.reply(MIP, retire(PC, MIP, 6, TIMER, csr_read=1), lines=TIMER)
        self.edge(irq(NEXT), before=retire(PC, MIP, 6, SW, csr_read=1), lines=SW)
        # Withdraw the line before arbitration is sampled. No interrupt.
        self.edge(R, before=fetch(NEXT), req_ready=1)
        zero = 0x30005073  # csrwi mstatus,0
        self.reply(zero, retire(NEXT, zero, csr_write=1), lines=EXT)
        self.edge(fetch(NEXT+4), lines=EXT, changes=dict(mstatus=0x1800))
        self.accept(lines=ALL)
        clear = 0x34405373  # csrrwi x6,mip,0; the input lines remain pending.
        self.reply(clear, retire(NEXT+4, clear, 6, ALL, csr_read=1, csr_write=1), lines=ALL)
        self.edge(fetch(NEXT+8), lines=ALL)
        self.accept(lines=ALL)
        self.reply(START, retire(NEXT+8, START, csr_write=1), lines=ALL)
        self.edge(irq(NEXT+12), lines=ALL, changes=dict(mstatus=0x1808))
        self.edge(fetch(HANDLER), lines=ALL, changes=saved(NEXT+12, 0x8000000B))
        self.mret(NEXT+12)


def plan():
    from .scenarios import delayed, exceptions, resets
    script = Plan()
    script.simultaneous()
    script.redirected()
    script.memory()
    script.live()
    delayed(script)
    exceptions(script)
    resets(script)
    return script
