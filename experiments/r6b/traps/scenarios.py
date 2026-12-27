"""Hand-derived trap cause, value and retirement effects for each local program."""
from . import (ADDI, ALL, BASE, EXT, HANDLER, JAL, LOAD, LOAD_REQ, MIP, MRET, NEXT,
               PC, R, STORE, TIMER, WRONG, fetch, irq, retire, saved, store_req)

# name, instruction shown at entry, cause, mtval
EXCEPTIONS = (
    ("fetch_error", 0, 1, PC),
    ("prefetch_error", 0, 1, NEXT),
    ("load_error", LOAD, 5, 7),
    ("store_error", STORE, 7, 6),
    ("load_misaligned", 0x00202283, 4, 2),        # lw x5,2(x0)
    ("store_misaligned", 0x005013A3, 6, 7),       # sh x5,7(x0)
    ("target_misaligned", 0x0020036F, 0, PC+2),   # jal x6,2
    ("illegal", 0xFFFFFFFF, 2, 0xFFFFFFFF),
    ("readonly", 0xF1401073, 2, 0xF1401073),      # csrw mhartid,x0
    ("breakpoint", 0x00100073, 3, PC),
    ("ecall", 0x00000073, 11, 0),
)


def exceptions(p):
    for name, word, cause, tval in EXCEPTIONS:
        p.begin(name)
        pc = NEXT if name == "prefetch_error" else PC
        entry = dict(trap=1, pc=pc, insn=word)
        p.accept()
        if name == "prefetch_error":
            p.reply(ADDI, retire(PC, ADDI, 6, 49) | fetch(NEXT))
            p.accept()
            p.edge(R)  # Boundary sampled with all lines low. The fetch is live.
        if cause == 1:
            p.reply(WRONG, entry, lines=ALL, error=1)
        elif cause in (5, 7):
            request = LOAD_REQ if cause == 5 else store_req(0xFFFF)
            p.reply(word, request, lines=ALL)
            p.edge(request, lines=ALL)
            p.accept(lines=ALL)
            p.edge(R, lines=ALL, rsp_error=1)
            p.reply(0x11223344, entry, lines=ALL, error=1)
        else:
            p.reply(word, {}, lines=ALL)
            p.edge(entry, lines=ALL)
        # A new interrupt must not overtake a synchronous fault. The handler
        # sees MIE=0, MPIE=1, and x5 unchanged even after a failed load.
        p.edge(fetch(HANDLER), lines=ALL, changes=saved(pc, cause, tval))
        p.read_csr(HANDLER, 0x34102373, pc)
        p.read_csr(HANDLER+4, 0x34202373, cause)
        p.read_csr(HANDLER+8, 0x34302373, tval)
        p.accept()
        word = 0x34029073  # csrw mscratch,x5
        p.reply(word, retire(HANDLER+12, word, csr_write=1))
        p.edge(fetch(HANDLER+16), changes=dict(mscratch=0xFFFFFFFF))
        p.read_csr(HANDLER+16, 0x34002373, 0xFFFFFFFF)
        p.accept()
        p.reply(MRET, retire(HANDLER+20, MRET, target=pc))
        p.edge(fetch(pc), changes=dict(mstatus=0x1888))


def delayed(p):
    p.begin("irq_before_response")
    p.accept()
    p.reply(ADDI, retire(PC, ADDI, 6, 49) | fetch(NEXT))
    p.accept()
    p.edge(R, lines=TIMER, before=R | irq(NEXT), changes=saved(NEXT, 0x80000007))
    p.edge(R, lines=EXT, rsp_error=1, rdata=MRET)
    p.reply(WRONG, fetch(HANDLER), lines=EXT)
    p.mret(NEXT)
    p.read_csr(NEXT, 0x34102373, NEXT)

    p.begin("no_rearbitrate")
    p.accept()
    p.reply(JAL, retire(PC, JAL, 6, NEXT, target=PC+8) | fetch(NEXT))
    p.accept()
    p.edge(R)
    # Wrong-path error and late interrupt. The boundary has already passed.
    p.reply(WRONG, fetch(PC+8), lines=EXT, error=1)
    p.accept(lines=EXT)
    p.reply(MIP, retire(PC+8, MIP, 6, 0, csr_read=1))
    p.edge(fetch(PC+12))


def resets(p):
    for cut in ("stalled", "interrupt", "drain", "load_reply", "csr", "trap", "mret"):
        p.begin("reset_"+cut)
        p.accept()
        reset = dict(rst=1)
        if cut in ("stalled", "interrupt", "drain", "mret"):
            p.reply(ADDI, retire(PC, ADDI, 6, 49) | fetch(NEXT))
            if cut == "stalled":
                p.edge(fetch(NEXT))
                reset.update(req_ready=1)
            else:
                p.accept()
                reset.update(rsp_valid=1, rdata=WRONG)
                if cut == "interrupt":
                    reset.update(lines=EXT, before=irq(NEXT) | R)
                else:
                    p.edge(R, lines=EXT, before=irq(NEXT) | R, changes=saved(NEXT, 0x8000000B))
                    if cut == "mret":
                        p.reply(WRONG, fetch(HANDLER))
                        p.accept()
                        p.reply(MRET, retire(HANDLER, MRET, target=NEXT))
                        reset = dict(rst=1)
        elif cut == "load_reply":
            p.reply(LOAD, LOAD_REQ)
            p.accept()
            reset.update(rsp_valid=1, rdata=0xBB000000)
        elif cut == "csr":
            word = 0x34029073
            p.reply(word, retire(PC, word, csr_write=1))
        else:
            p.reply(0xFFFFFFFF, {})
            p.edge(dict(trap=1, pc=PC, insn=0xFFFFFFFF))
        p.edge(fetch(BASE), **reset)
        # Re-read x5 and mscratch after reset. No pre-reset effect can leak.
        p.accept()
        word = 0x00128313
        p.reply(word, retire(BASE, word, 6, 1) | fetch(BASE+4))
        p.accept()
        p.reply(0x34002373, retire(BASE+4, 0x34002373, 6, 0, csr_read=1))
        p.edge(fetch(BASE+8))
