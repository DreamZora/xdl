"""Manually placed port and commit events. No CPU model or DUT traces."""
from ...interrupts import local
from . import BASE, HANDLER, PROGRAM, RX, TX, expected, irq_events


def _edge(activity=None, *, fetch=None, response=False, saved=None, **signals):
    # Only fields inspected by the event checker are populated. These are
    # synthetic observations, not full cycle vectors for a simulator.
    before = dict.fromkeys(local.OUTPUTS, 0) | (activity or {})
    if fetch is not None:
        before.update(req_valid=1, fetch=1, addr=fetch, size_code=2, strb=15)
    if response:
        before["rsp_ready"] = 1
    return dict.fromkeys(local.INPUTS, 0) | signals, saved or {}, before


def _accept(addr, retiring=None):
    return _edge(retiring, fetch=addr, req_ready=1)


def _reply(word, *, error=0):
    return _edge(response=True, rsp_valid=1, rsp_error=error, rdata=word)


def redirects():
    lui, addi, add, branch, jump, load, use, store = expected()
    pop = dict(req_valid=1, addr=RX, size_code=2, strb=15)
    send = dict(req_valid=1, addr=TX, size_code=2, strb=15, write_en=1, wdata=0x64)
    return [
        _edge(rst=1),
        _accept(BASE), _reply(PROGRAM[0]),
        _accept(BASE+4, lui), _reply(PROGRAM[1]),
        _accept(BASE+8, addi), _reply(PROGRAM[2]),
        _accept(BASE+12, add), _reply(PROGRAM[3]),
        # BEQ retires once even though its wrong-path offer stalls.
        _edge(branch, fetch=BASE+16), _edge(fetch=BASE+16), _accept(BASE+16),
        _edge(response=True), _reply(PROGRAM[4]),
        _accept(BASE+20), _reply(PROGRAM[5]),
        # The wrong-path store word returns with an error and must drain.
        _accept(BASE+24, jump), _edge(response=True), _reply(PROGRAM[6], error=1),
        _accept(BASE+28), _reply(PROGRAM[7]),
        _edge(pop), _edge(pop, req_ready=1), _edge(response=True), _reply(0x5a), _edge(load),
        _accept(BASE+32), _reply(PROGRAM[8]),
        _accept(BASE+36, use), _reply(PROGRAM[9]),
        _edge(send, req_ready=1), _reply(0), _edge(store),
    ]


def interrupted(*, stalled):
    vector, bits, enable, value, start, alu, irq, mret, fence = irq_events(synthetic=True)
    saved = dict(mepc=BASE+24, mcause=0x8000000b, mtval=0, mstatus=0x1880)
    rows = [
        _edge(rst=1),
        _accept(BASE), _reply(vector["insn"]), _edge(vector),
        _accept(BASE+4), _reply(bits["insn"]),
        _accept(BASE+8, bits), _reply(enable["insn"]), _edge(enable),
        _accept(BASE+12), _reply(value["insn"]),
        _accept(BASE+16, value), _reply(start["insn"]), _edge(start),
        _accept(BASE+20), _reply(alu["insn"]),
    ]
    if stalled:
        rows.extend([
            _edge(alu, fetch=BASE+24),
            _edge(irq, fetch=BASE+24, meip=1, saved=saved),
            _accept(BASE+24), _edge(response=True), _reply(fence["insn"]),
        ])
    else:
        rows.extend([
            _accept(BASE+24, alu),
            _edge(irq, response=True, meip=1, saved=saved,
                  rsp_valid=1, rsp_error=1, rdata=0xffffffff),
        ])
    # Refetch the same PC after MRET. The discarded response cannot supply it.
    return rows + [
        _accept(HANDLER), _reply(mret["insn"]), _edge(mret),
        _accept(BASE+24), _reply(fence["insn"]), _edge(fence),
    ]
