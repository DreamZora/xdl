"""Reconstruct trap firmware transactions from the five AXI ports and APB."""
from hashlib import sha256
from struct import unpack_from

from ..mcu import bridge, uart
from ..mcu.audit import EXIT, ROM, _accesses, _compare, _equal, _transactions

UNMAPPED = 0x40000000


def _cpu(rows, image, base):
    """Require each instruction's transfers to finish before its event edge."""
    transfers = []
    rejected = []
    issued = responses = write_data = 0
    traps = 0
    # Only these faults can reach an AXI target. Other bad accesses must
    # stop at the core (alignment) or the source bridge (narrow UART read).
    failures = {
        (5, UNMAPPED + 3): ("R", UNMAPPED, 0, 0, 3),
        (7, UNMAPPED + 2): ("W", UNMAPPED, 12, 0x035A0000, 3),
        (5, base + 0x300): ("R", base + 0x300, 0, 0, 2),
        (7, base + 0x24): ("W", base + 0x24, 1, 0x5A, 2),
    }
    for n, (_, after, pre) in enumerate(rows[1:], 2):
        for ch in ("ar", "aw"):
            issued += pre[f"m0_{ch}valid"] & pre[f"m0_{ch}ready"]
        for ch in ("r", "b"):
            responses += pre[f"m0_{ch}valid"] & pre[f"m0_{ch}ready"]
        write_data += (pre["m0_wvalid"] & pre["m0_wready"]) - (pre["m0_bvalid"] & pre["m0_bready"])
        if not (pre["retire"] or pre["trap"]):
            continue
        label = f"sample {n}"
        if any(pre[f"m0_{ch}valid"] for ch in ("ar", "aw", "w", "r", "b")):
            raise ValueError(f"{label} m0 active on trap or retirement")
        _equal(label + " outstanding accesses", (issued - responses, write_data), (0, 0))
        pc, insn = pre["pc"], pre["insn"]
        trapping = pre["trap"]
        cause = after["mcause"] if trapping else None
        if cause == 1:
            _equal(label + " fetch fault", (pc, insn, after["mtval"]), (UNMAPPED, 0, pc))
            transfers.append(("F", pc, 0, 0, 3))
        else:
            if pc % 4 or not ROM <= pc <= ROM + len(image) - 4:
                raise ValueError(f"{label} unexpected fetch {pc:#x}")
            _equal(label + " instruction", insn, unpack_from("<I", image, pc - ROM)[0])
            transfers.append(("F", pc, 0, insn, 0))

        addr, data = pre["mem_addr"], pre["mem_data"]
        read, write = pre["rmask"], pre["wmask"]
        op = insn & 127
        if trapping:
            traps += 1
            _equal(label + " fault side effects",
                   (pre["retire"], pre["rd_we"], addr, read, write, data), (0,)*6)
            key = cause, after["mtval"]
            if key in failures:
                transfers.append(failures[key])
            elif cause in (4, 5, 6, 7):
                rejected.append((n, key))
        elif op == 3:
            if addr - base not in (4, 8, 0x24):
                raise ValueError(f"{label} unexpected load address {addr:#x}")
            _equal(label + " load", (read, write, pre["rd_data"]), (15, 0, data))
            transfers.append(("R", addr, 0, data, 0))
        elif op == 0x23:
            if addr != base and not EXIT <= addr < EXIT+1024:
                raise ValueError(f"{label} unexpected store address {addr:#x}")
            _equal(label + " store", (read, write), (0, 1 if addr == base else 15))
            transfers.append(("W", addr, write, data, 0))
        else:
            _equal(label + " non-memory instruction", (addr, read, write, data), (0,)*4)
        _equal(label + " m0 responses through event", responses, len(transfers))
    _compare("local rejection", [key for _, key in rejected],
             [(4, EXIT+1), (6, EXIT+2), (5, base+4)])
    return transfers, traps, rejected[-1][0]


def _ram(writes, expected, traps):
    # The handler appends four words per entry. Include zero-valued words
    # explicitly: an omitted store can leave the correct final signature.
    _equal("RAM signature size", len(expected), 1024)
    _equal("log entries", traps, 16)
    offsets = [*range(4, 4 + traps*16, 4), 0]
    _compare("RAM log and exit", writes,
             (("W", EXIT+k, 15, unpack_from("<I", expected, k)[0], 0) for k in offsets))
    observed = bytearray(1024)
    for _, addr, _, data, _ in writes:
        observed[addr-EXIT:addr-EXIT+4] = data.to_bytes(4, "little")
    _equal("EXIT", writes[-1][3], 1)
    digest = sha256(observed).hexdigest()
    _equal("RAM digest", digest, sha256(expected).hexdigest())
    return digest


def _peripherals(rows, events, base, guard_at):
    # Exactly one read consumes the byte, after the fault and its handler.
    # An illegal PWM write must leave even the disabled threshold at zero.
    header = [("R", base+0x300, 0, 0, 2), ("W", base+0x24, 1, 0x5A, 2),
              ("R", base+0x24, 0, 0, 0), ("W", base, 1, 0x41, 0)]
    _compare("APB first accesses", (t for _, t in events[:4]), header)
    polls = events[4:-1]
    if not 1 <= len(polls) <= 16:
        raise ValueError(f"unexpected UART poll count {len(polls)}")
    tx = events[3][0]
    start, ready = tx+17, tx+57
    consume, last = events[-1]
    _equal("UART RX read", last, ("R", base+4, 0, 0x5A, 0))
    if not ready < polls[-1][0] < guard_at < consume:
        raise ValueError("missing UART status, protection fault or delayed read")
    for n, access in polls:
        _equal(f"sample {n} UART status", access, ("R", base+8, 0, 1 + 2*int(n > ready), 0))
    _equal("UART TX", uart.decode(rows), [0x41])
    _equal("UART launch", next(n for n, (_, p, _) in enumerate(rows, 1) if not p["tx"]), tx+1)
    frame = uart.frame(0x5A)
    for n, (pins, out, _) in enumerate(rows, 1):
        bit = frame[n-start] if 0 <= n-start < len(frame) else 1
        _equal(f"sample {n} UART RX", pins["rx"], bit)
        _equal(f"sample {n} uart_irq", out["uart_irq"], int(ready <= n < consume))
        for pin in ("pwm", "gpio_out", "timer_irq", "spi_irq", "i2c_irq", "wd_reset", "wd_cause"):
            _equal(f"sample {n} {pin}", out[pin], 0)
    return dict(tx_at=tx, rx_at=start, ready_at=ready, rejected_at=guard_at, read_at=consume,
                polls=len(polls))


def audit(rows, image: bytes, io_base: int, expected_ram: bytes):
    """Audit one complete traps.S execution without consulting the CPU model."""
    _equal("reset", [n for n, (pins, _, _) in enumerate(rows, 1) if pins["rst"]], [1])
    apb = bridge.check_apb(rows)
    events = list(_accesses(rows))
    cpu, traps, guard_at = _cpu(rows, image, io_base)
    ports = {port: list(_transactions(port, rows)) for port in ("m0", "m1", "s0", "s1", "s2")}
    _compare("m0", ports["m0"], cpu)
    _compare("m1", ports["m1"], [])
    _compare("ROM", ports["s0"], (t for t in cpu if ROM <= t[1] < EXIT))
    _compare("RAM", ports["s1"], (t for t in cpu if EXIT <= t[1] < EXIT+1024))
    _compare("MMIO", ports["s2"], (t for t in cpu if io_base <= t[1] < io_base+4096))
    _compare("s2 to APB", ports["s2"], (t for _, t in events))
    errors = [t for t in cpu if t[-1]]
    _compare("AXI errors", [(t[0], t[-1]) for t in errors],
             [("R", 3), ("W", 3), ("R", 2), ("W", 2), ("F", 3)])
    return dict(ports={k: len(v) for k, v in ports.items()}, apb=apb,
                errors=[list(t) for t in errors], ram_sha256=_ram(ports["s1"], expected_ram, traps),
                uart=_peripherals(rows, events, io_base, guard_at))
