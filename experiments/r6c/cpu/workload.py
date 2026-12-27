"""Check the reviewed programs' ordered side effects, independently of loop timing."""
from ...mcu.audit import _compare, _equal
from .. import control as cfg
from .. import firmware as fw


def _finish(errors):
    yield "CSR", "mstatus", 0x1888
    for i in range(64):
        value = 0xc0804000 + i*0x01010101
        yield "R", fw.SRC + 4*i, value
        yield "R", fw.DST + 4*i, value if i < 63 else 0x3cc3a53f
    for offset in (0x3c, 0x140, 0x1fc, 0x300):
        yield "R", fw.DATA + offset, 0x3cc3a55a
    yield "W", fw.IRQ_COUNT, 1 + errors
    yield "W", fw.ERROR_COUNT, errors
    yield "W", fw.EXIT, 1


def check(events, profile):
    """Events are memory accesses, CSR reads, and interrupt/return markers."""
    errors = int(profile == "retry")
    setup = [("CSR", "mstatus", 0x1800), ("W", cfg.SRC, fw.SRC), ("W", cfg.DST, fw.DST),
             ("W", cfg.LENGTH, 253), ("W", cfg.COMMAND, 1)]
    _compare("DMA setup", events[:len(setup)], setup)
    finish = list(_finish(errors))
    _compare("firmware readback and exit", events[-len(finish):], finish)
    waiting = events[len(setup):-len(finish)]
    main = []
    services = []
    index = 0
    while index < len(waiting):
        item = waiting[index]
        if item[0] != "IRQ":
            main.append(item)
            index += 1
            continue
        error = errors and not services
        status = 4 if error else 2
        handler = [("IRQ", status), ("CSR", "mcause", 0x8000000b),
                   ("CSR", "mtval", 0), ("CSR", "mip", 2048),
                   ("R", cfg.COMMAND, status), ("W", cfg.COMMAND, 2),
                   ("R", cfg.COMMAND, 0), ("CSR", "mip", 0)]
        if error:
            handler.append(("W", cfg.COMMAND, 1))
        handler.append(("MRET",))
        _compare(f"interrupt {len(services)+1}", waiting[index:index+len(handler)], handler)
        services.append(status)
        index += len(handler)
    _equal("services", services, [4, 2] if errors else [2])
    if not main:
        raise ValueError("missing wait loop")
    if profile == "race":
        # A handler may split an unfinished read/increment/store sequence.
        _compare("scratch loop", main, (("RW"[i%2], fw.SCRATCH, (i+1)//2)
                                        for i in range(len(main))))
        _equal("unpaired scratch load", len(main) % 2, 0)
    else:
        # Data is independently checked against STATUS at the AR handshake.
        for i, item in enumerate(main, 1):
            _equal(f"poll {i}", item[:2], ("R", cfg.COMMAND))
    return dict(services=services, scratch=len(main)//2 if profile == "race" else 0,
                polls=0 if profile == "race" else len(main), pairs=64, guards=4, exit=1)
