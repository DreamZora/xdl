"""Independent retirement and interrupt audit for the R6c.4 CPU fixtures."""
from ...interrupts.bus import retired_accesses
from ...machine.local import MRET
from ...mcu.audit import ROM, _equal
from ...r5 import RETIRE, retirement
from .. import firmware
from . import transfers, workload

RESET = dict(mstatus=0x1800, mie=0, mtvec=ROM, mscratch=0, mepc=0, mcause=0, mtval=0)
SETUP = [("mtvec", firmware.HANDLER), ("mie", 2048), ("mstatus", 0x1808)]


def _commit(label, pins, regs):
    word = pins["insn"]
    if word & 0xfe00707f != 0x33:
        retirement._commit(label, pins, regs)
        return
    # The copy loop also uses ADD to advance the expected source pattern.
    rd = (word >> 7) & 31
    value = (regs[word >> 15 & 31] + regs[word >> 20 & 31]) & 0xffffffff
    _equal(label + " ADD", (pins["next_pc"], pins["rd_we"], pins["rd"],
                            pins["rd_data"], pins["csr_read"], pins["csr_write"]),
           (pins["pc"]+4, int(rd != 0), rd, value if rd else 0, 0, 0))


def _status(label, view, state):
    for key, value in state.items():
        _equal(f"{label} {key}", view[key], value)
    busy, done, error = view["busy"], view["done"], view["error"]
    if busy + done + error > 1:
        raise ValueError(f"{label} conflicting DMA status")
    _equal(label + " interrupt line", (view["irq"], view["meip"], view["mip"]),
           (done | error, done | error, (done | error) << 11))
    return busy + 2*done + 4*error


def _csr(label, state, pins, regs, setup, events):
    word = pins["insn"]
    name = retirement.CSR[word >> 20]
    if pins["csr_read"]:
        events.append(("CSR", name, pins[name]))
    if pins["csr_write"]:
        source, f3 = word >> 15 & 31, word >> 12 & 7
        operand = source if f3 == 6 else regs[source]
        value = operand if f3 == 1 else pins[name] | operand
        setup.append((name, value))
        _equal(label + " setup", setup, SETUP[:len(setup)])
        state[name] = value


def _retired(rows, useful, rom):
    """Only reset and a preceding retirement open a fresh IRQ boundary here."""
    regs, pending, events, setup = [0]*32, [], [], []
    retired = 0
    entries, returns = [], []
    state, pc = RESET.copy(), ROM
    status = _status("reset", rows[0][1], state)
    _equal("reset DMA", status, 0)
    boundary = True
    for n, (_, post, pre) in enumerate(rows[1:], 2):
        label = f"sample {n}"
        _equal(label + " DMA", _status(label, pre, state), status)
        enabled = state["mstatus"] & 8 and state["mie"] & pre["mip"]
        irq = int(boundary and bool(enabled))
        _equal(label + " interrupt", (pre["trap"], pre["interrupt"]), (irq, irq))
        _equal(label + " fault", pre["fault"], 0)
        if n in useful:
            pending.append(useful[n])
        if irq or pre["retire"]:
            if n in useful:
                raise ValueError(f"{label} response on retirement or IRQ")
            _equal(label + " PC", pre["pc"], pc)
            before = tuple(regs)
            expected = retired_accesses(n, pre, rom, regs)
            _equal(label + " transfers", pending, expected)
            pending.clear()
            if irq:
                for key in ("rd", "rd_data", "next_pc", "csr_read", "csr_write"):
                    _equal(f"{label} IRQ {key}", pre[key], 0)
                _equal(label + " setup", setup, SETUP)
                _equal(label + " nested IRQ", len(entries), len(returns))
                state.update(mepc=pc, mstatus=0x1880, mcause=0x8000000b, mtval=0)
                pc = state["mtvec"]
                entries.append(n)
                events.append(("IRQ", status))
            else:
                _commit(label, pre, before)
                retired += 1
                pc = pre["next_pc"]
                if pre["insn"] == MRET:
                    _equal(label + " MRET frame", (len(entries), pre["mip"], state["mstatus"]),
                           (len(returns)+1, 0, 0x1880))
                    state["mstatus"] = 0x1888
                    returns.append(n)
                    events.append(("MRET",))
                elif pre["csr_read"] or pre["csr_write"]:
                    _csr(label, state, pre, before, setup, events)
                elif len(expected) == 2:
                    op, address, _, data, _ = expected[-1]
                    events.append((op, address, data))
        else:
            for key in RETIRE:
                _equal(f"{label} idle {key}", pre[key], 0)
        boundary = bool(pre["retire"])
        after = _status(label + " post", post, state)
        if status != 1:
            _equal(label + " command", after, 1 if pre["start"] else 0 if pre["ack"] else status)
        elif not after:
            raise ValueError(f"{label} DMA completion lost")
        status = after
    last = rows[-1][2]
    _equal("exit retirement", (last["retire"], last["pc"], last["mem_addr"], last["wmask"],
                               last["mem_data"], status), (1, firmware.FINISH, firmware.EXIT, 15, 1, 0))
    return events, dict(retired=retired, irq_count=len(entries), mret_count=len(returns),
                        irq_at=entries, mret_at=returns)


def audit(rows, profile):
    """Check actual SoC observations up to and including the final store retirement."""
    if len(rows) < 2 or rows[0][2] is not None:
        raise ValueError("missing reset or execution")
    _equal("reset", [i for i, (pins, _, _) in enumerate(rows, 1) if pins["rst"]], [1])
    rom = firmware.image(profile)
    useful, bus = transfers.decode(rows, rom)
    events, cpu = _retired(rows, useful, rom)
    return cpu | bus | workload.check(events, profile)
