"""Check the two reviewed ELF programs against retired state and AHB completions."""
from ..interrupts.bus import retired_accesses
from ..machine.local import MRET
from ..mcu.audit import EXIT, ROM, _equal
from ..rv32.isa.model import MASK, signed

CSR = {0x300: "mstatus", 0x304: "mie", 0x305: "mtvec", 0x341: "mepc",
       0x342: "mcause", 0x343: "mtval", 0x344: "mip"}


def _commit(label, pins, regs):
    """Verify the writeback and branch subset used by the logging programs."""
    pc, word = pins["pc"], pins["insn"]
    op, rd, f3 = word & 127, (word >> 7) & 31, (word >> 12) & 7
    rs1, rs2 = word >> 15 & 31, word >> 20 & 31
    a, b = regs[rs1], regs[rs2]
    target, value = pc + 4, None
    read = write = 0
    if op == 0x37:
        value = word & 0xfffff000
    elif op == 0x13 and f3 in (0, 7):
        immediate = signed(word >> 20, 12)
        value = a + immediate if f3 == 0 else a & immediate
    elif op == 0x13 and f3 == 5 and word >> 25 == 0:
        value = a >> rs2
    elif op == 0x33 and f3 == 4 and word >> 25 == 0:
        value = a ^ b
    elif op == 0x63 and f3 in (0, 1, 5, 7):
        if {0: a == b, 1: a != b, 5: signed(a) >= signed(b), 7: a >= b}[f3]:
            offset = (word >> 31 << 12 | (word & 128) << 4 |
                      (word >> 20 & 0x7e0) | (word >> 7 & 0x1e))
            target = pc + signed(offset, 13)
    elif op == 0x6f:
        offset = (word >> 31 << 20 | (word & 0xff000) |
                  (word >> 9 & 0x800) | (word >> 20 & 0x7fe))
        value, target = pc + 4, pc + signed(offset, 21)
    elif word == MRET:
        target = pins["mepc"]
    elif op == 0x73 and f3 in (1, 2, 6) and word >> 20 in CSR:
        read, write = int(f3 != 1 or rd != 0), int(f3 == 1 or rs1 != 0)
        value = pins[CSR[word >> 20]]
    elif op == 3:
        value = pins["mem_data"]  # Also compared with the completed read.
    elif op != 0x23:
        raise ValueError(f"{label} unexpected instruction {word:#x}")
    _equal(label + " next PC", pins["next_pc"], target & MASK)
    _equal(label + " CSR access", (pins["csr_read"], pins["csr_write"]), (read, write))
    result = (1, rd, value & MASK) if rd and value is not None else (0, 0, 0)
    _equal(label + " writeback", (pins["rd_we"], pins["rd"], pins["rd_data"]), result)


def check(rows, completed, image):
    """Each blocking instruction must own exactly its earlier F and optional R/W."""
    if len(rows) < 2 or any(not 2 <= n <= len(rows) for n in completed):
        raise ValueError("missing execution or out-of-range AHB completion")
    regs = [0]*32
    pending = []
    active = False
    pc = ROM
    for n, (_, _, pre) in enumerate(rows[1:], 2):
        label = f"sample {n}"
        _equal(label + " fault", pre["fault"], 0)
        _equal(label + " AHB completion", n in completed, bool(active and pre["hready"]))
        if n in completed:
            pending.append(completed[n])
            active = False
        if pre["htrans"]:
            active = True
        if not pre["retire"] and not pre["trap"]:
            for pin in ("rd_we", "csr_read", "csr_write", "rmask", "wmask", "interrupt"):
                _equal(f"{label} {pin} without retirement", pre[pin], 0)
            continue
        if active or n in completed:
            raise ValueError(f"{label} AHB active on trap or retirement")
        _equal(label + " PC", pre["pc"], pc)
        before = tuple(regs)
        expected = retired_accesses(n, pre, image, regs)
        if not pre["trap"]:
            _equal(label + " unexpected interrupt", pre["interrupt"], 0)
            _commit(label, pre, before)
        _equal(label + " AHB transfers", pending, expected)
        pending.clear()
        pc = pre["mtvec"] if pre["trap"] else pre["next_pc"]
        if n == len(rows):
            _equal(label + " exit word", expected[-1:], [("W", EXIT, 15, 1, 0)])
    _equal("committed exit", rows[-1][2]["retire"], 1)
