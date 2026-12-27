"""Fixed machine words and architectural expectations, independent of either core."""
from ...interrupts import local
from ...machine.local import HANDLER, LOAD, MRET, wb
from ...rv32.contract import BASE
from ...rv32.core.oracle import RESPONSE, request

PROGRAM = (0x00001537, 0x00500293, 0x00528333, 0x00630463, 0x00452003,
           0x008003ef, 0x00652023, 0x00452403, 0x006404b3, 0x00952023)
RX, TX = 0x1004, 0x1000


def expected():
    """Eight in-order retirements. Skipped instructions remain in PROGRAM."""
    return (
        wb(BASE, PROGRAM[0], 10, 0x1000),
        wb(BASE+4, PROGRAM[1], 5, 5),
        wb(BASE+8, PROGRAM[2], 6, 10),
        wb(BASE+12, PROGRAM[3], next_pc=BASE+20),
        wb(BASE+20, PROGRAM[5], 7, BASE+24, next_pc=BASE+28),
        wb(BASE+28, PROGRAM[7], 8, 0x5a, mem_addr=RX, rmask=15, mem_data=0x5a),
        wb(BASE+32, PROGRAM[8], 9, 0x64),
        wb(BASE+36, PROGRAM[9], mem_addr=TX, wmask=15, mem_data=0x64),
    )


def irq_events(*, synthetic=False):
    # The synthetic case interrupts after an ALU retirement with a younger
    # offer on the port. FENCE ends the run without leaving another offer.
    pc, nxt = BASE+20, BASE+24
    return (
        wb(BASE, 0x30585073, csr_write=1),
        wb(BASE+4, 0xfff00293, 5, 0xffffffff),
        wb(BASE+8, 0x30429073, csr_write=1),
        wb(BASE+12, 0x05500293, 5, 0x55),
        wb(BASE+16, local.START, csr_write=1),
        wb(pc, local.ADDI, 6, 0x56) if synthetic else
        wb(pc, LOAD, 5, 0xe7, mem_addr=7, rmask=8, mem_data=0xe7000000),
        local.irq(nxt),
        wb(HANDLER, MRET, next_pc=nxt),
        wb(nxt, 0x0ff0000f) if synthetic else wb(nxt, local.ADDI, 6, 0xe8),
    )


def old_rows(irq=False):
    """Explicit timing on the R6a.2 non-overlapped core."""
    target = local.Schedule()
    if irq:
        target.wait("load", "success")
        return target.rows
    target.edge(rst=1)
    for commit in expected():
        address = commit.get("mem_addr")
        access = (request(RX) if address == RX else request(TX, write=1, value=0x64))
        target.execute(commit["insn"], access if address is not None else commit)
        if address is not None:
            target.edge()
            target.edge()
            target.edge(RESPONSE, req_ready=1)
            target.edge(rsp_error=1, rdata=0xffffffff)
            target.edge(rdata=PROGRAM[4])
            target.edge(commit, rsp_valid=1, rdata=0x5a if address == RX else 0)
        target.fetch(commit["next_pc"])
    return target.rows


def audit(rows, *, overlap=False, scenario="dependencies"):
    """Check the frozen workload. Return serializable pre-edge observations."""
    from .events import inspect
    if scenario == "dependencies":
        plan = expected()
    elif scenario in ("load_irq", "cancel_irq"):
        plan = irq_events(synthetic=scenario == "cancel_irq")
    else:
        raise ValueError(f"unknown scenario {scenario}")
    return inspect(rows, plan, overlap=overlap)
