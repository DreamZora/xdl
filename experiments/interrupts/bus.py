"""Audit the device workload using only the program bytes and captured wires."""
from hashlib import sha256
from struct import unpack_from

from ..mcu import bridge, uart
from ..mcu.audit import EXIT, ROM, _accesses, _compare, _equal, _transactions

MASK = 0xffffffff


def retired_accesses(n, pre, image, regs):
    """Check one boundary against the ELF and update the observed register file.

    Only an ordinary retirement contributes a fetch and optional transfer.
    The caller independently checks when its own bus completes each access.
    """
    label = f"sample {n}"
    transfers = []
    pc, word = pre["pc"], pre["insn"]
    memory = pre["mem_addr"], pre["rmask"], pre["wmask"], pre["mem_data"]
    if pre["trap"]:
        # IRQ entry precedes instruction issue. Even an unretired fetch
        # must be rejected if it crossed the interrupt boundary.
        _equal(label + " interrupt", (pre["interrupt"], pre["retire"], pre["rd_we"],
                                      word, *memory), (1,) + (0,)*7)
    else:
        if pc % 4 or not ROM <= pc <= ROM + len(image) - 4:
            raise ValueError(f"{label} unexpected fetch {pc:#x}")
        _equal(label + " instruction", word, unpack_from("<I", image, pc - ROM)[0])
        transfers.append(("F", pc, 0, word, 0))
        op, rd = word & 127, word >> 7 & 31
        if op in (3, 0x23):
            _equal(label + " word size", word >> 12 & 7, 2)
            offset = word >> 20 if op == 3 else (word >> 25 << 5) | rd
            addr = (regs[word >> 15 & 31] + (offset ^ 2048) - 2048) & MASK
            _equal(label + " aligned access", addr % 4, 0)
            if op == 3:
                data = memory[3]
                _equal(label + " load", memory, (addr, 15, 0, data))
                _equal(label + " destination", (pre["rd_we"], pre["rd"], pre["rd_data"]),
                       (int(rd != 0), rd, data if rd else 0))
                transfers.append(("R", addr, 0, data, 0))
            else:
                data = regs[word >> 20 & 31]
                _equal(label + " store", memory, (addr, 0, 15, data))
                _equal(label + " store writeback", pre["rd_we"], 0)
                transfers.append(("W", addr, 15, data, 0))
        else:
            _equal(label + " non-memory instruction", memory, (0,)*4)
        if pre["rd_we"]:
            _equal(label + " destination", pre["rd"], rd)
            if rd == 0:
                raise ValueError(f"{label} writeback to x0")
            regs[rd] = pre["rd_data"]
    return transfers


def _cpu(rows, image):
    """Reconstruct aligned LW/SW accesses from retired operands and the ELF."""
    regs = [0]*32
    transfers = []
    issued = responses = data_beats = 0
    for n, (pins, _, pre) in enumerate(rows[1:], 2):
        if pins["m1_awvalid"] or pins["m1_wvalid"] or pins["m1_arvalid"]:
            raise ValueError(f"sample {n} request from idle m1")
        for ch in ("ar", "aw"):
            issued += pre[f"m0_{ch}valid"] & pre[f"m0_{ch}ready"]
        for ch in ("r", "b"):
            responses += pre[f"m0_{ch}valid"] & pre[f"m0_{ch}ready"]
        data_beats += (pre["m0_wvalid"] & pre["m0_wready"]) - (pre["m0_bvalid"] & pre["m0_bready"])
        if not (pre["retire"] or pre["trap"]):
            continue
        label = f"sample {n}"
        if any(pre[f"m0_{ch}valid"] for ch in ("ar", "aw", "w", "r", "b")):
            raise ValueError(f"{label} m0 active on trap or retirement")
        _equal(label + " outstanding accesses", (issued - responses, data_beats), (0, 0))
        transfers.extend(retired_accesses(n, pre, image, regs))
        _equal(label + " responses through event", responses, len(transfers))
    _equal("committed exit", rows[-1][2]["retire"], 1)
    _equal("exit word", transfers[-1], ("W", EXIT, 15, 1, 0))
    return transfers


def _ram(writes, expected, cpu):
    # Verify the transfer sequence, including the stores of zero IDs.
    _equal("RAM signature size", len(expected), 1024)
    offsets = [44, *range(4, 44, 4), 0]
    _compare("RAM log and exit", writes,
             (("W", EXIT+k, 15, unpack_from("<I", expected, k)[0], 0) for k in offsets))
    # Count MMIO operations still to come at each write. This enforces
    # UART read -> log byte -> completion, then each source clear -> log pair,
    # independently of how many polling retries preceded service.
    remaining = 0
    gaps = []
    for op, addr, *_ in reversed(cpu):
        if EXIT <= addr < EXIT+1024:
            gaps.append(remaining)
        elif op != "F":
            remaining += 1
    _equal("RAM and MMIO order", gaps[::-1], [11, 10, 10, 8, 8, 6, 6, 5, 5, 2, 2, 0])
    observed = bytearray(1024)
    for _, addr, _, data, _ in writes:
        observed[addr-EXIT:addr-EXIT+4] = data.to_bytes(4, "little")
    digest = sha256(observed).hexdigest()
    _equal("RAM digest", digest, sha256(expected).hexdigest())
    return digest


def _devices(rows, events, base):
    """Determine the visible source windows from APB handshakes and board stimuli."""
    # Both programs use the same MMIO sequence, except for the bounded
    # number of PENDING reads before the first service.
    setup = [("W", 0x70, 3), ("W", 0x90, 1), ("W", 0x88, MASK), ("W", 0x8c, 0),
             ("W", 0x88, 128), ("W", 0, 0x41)]
    service = [("R", 0x78, 1), ("R", 4, 0x5a), ("W", 0x78, 1),
               ("R", 0x78, 2), ("W", 0x78, 2), ("R", 0x78, 2), ("W", 0x78, 2),
               ("W", 0x90, 0), ("W", 0x88, MASK), ("W", 0x8c, MASK), ("W", 0x88, MASK),
               ("R", 0x7c, 0), ("R", 0x74, 0)]
    times = [n for n, _ in events]
    accesses = [(op, address-base, data) for _, (op, address, _, data, _) in events]
    _compare("APB setup", accesses[:len(setup)], setup)
    _compare("APB service", accesses[-len(service):], service)
    polls = events[len(setup):-len(service)]
    if not 1 <= len(polls) <= 16:
        raise ValueError(f"unexpected PENDING poll count {len(polls)}")
    enable, msip, _, _, deadline, tx = times[:len(setup)]
    first, read, done, second, ack, third, last, clear, disarm, *_ = times[-len(service):]
    start, ready = tx+17, tx+57
    rises = [n for n, (pins, _, _) in enumerate(rows, 1) if pins["gpio_in"] & 1]
    _equal("GPIO pulses", rises, [tx+2, second+2])
    if not (rises[0] < first and second < rises[1] < ack):
        raise ValueError(f"expected second GPIO edge during service, got {rises}")
    _equal("UART TX", uart.decode(rows), [0x41])
    _equal("UART launch", next(n for n, (_, out, _) in enumerate(rows, 1) if not out["tx"]), tx+1)
    frame = uart.frame(0x5a)

    def pending(n):
        edge = rises[0] <= n < second or rises[1] <= n < third
        return 2*int(edge) + int(ready <= n < read)

    for n, item in polls:
        _equal(f"sample {n} PENDING", item, ("R", base+0x74, 0, pending(n-1), 0))
    _equal("PENDING before dispatch", polls[-1][1][3], 3)
    # Reset is sample 1. There are no mtime writes, so the counter after
    # sample n equals n-1. The first safe low-word update deasserts MTIP.
    expiry = max(deadline, 129)
    if not max(expiry, msip, ready) < first:
        raise ValueError("first claim before all interrupt classes were pending")
    for n, (pins, out, _) in enumerate(rows, 1):
        active = 1 if first <= n < done else 2 if second <= n < ack or third <= n < last else 0
        mei = int(n >= enable and pending(n) != 0 and not active)
        msi = int(msip <= n < clear)
        mti = int(expiry <= n < disarm)
        _equal(f"sample {n} rx", pins["rx"], frame[n-start] if start <= n < start+len(frame) else 1)
        expected = dict(irq_active=active, irq_pending=pending(n), uart_irq=int(ready <= n < read),
                        meip=mei, msip=msi, mtip=mti, mip=(mei << 11) | (mti << 7) | (msi << 3))
        for key, value in expected.items():
            _equal(f"sample {n} {key}", out[key], value)
        for key in ("gpio_out", "pwm", "timer_irq", "spi_irq", "i2c_irq", "wd_reset", "wd_cause"):
            _equal(f"sample {n} {key}", out[key], 0)
    return dict(tx_at=tx, rx_at=start, ready_at=ready, read_at=read, gpio_rises=rises,
                polls=len(polls), ids=[1, 2, 2], claims=[first, second, third],
                completions=[done, ack, last], msip=[msip, clear], mtip=[expiry, disarm])


def audit(rows, image: bytes, io_base: int, expected_ram: bytes):
    """Compare the CPU view, five AXI ports, APB, external pins and the RAM log."""
    _equal("reset", [n for n, (pins, _, _) in enumerate(rows, 1) if pins["rst"]], [1])
    apb = bridge.check_apb(rows)
    _equal("APB errors", apb["errors"], 0)
    events = list(_accesses(rows))
    cpu = _cpu(rows, image)
    ports = {port: list(_transactions(port, rows)) for port in ("m0", "m1", "s0", "s1", "s2")}
    _compare("m0", ports["m0"], cpu)
    _compare("m1", ports["m1"], [])
    _compare("ROM", ports["s0"], (t for t in cpu if t[0] == "F"))
    _compare("RAM", ports["s1"], (t for t in cpu if EXIT <= t[1] < EXIT+1024))
    _compare("MMIO", ports["s2"], (t for t in cpu if io_base <= t[1] < io_base+4096))
    _compare("s2 to APB", ports["s2"], (t for _, t in events))
    _equal("all requests routed", len(cpu), sum(len(ports[f"s{i}"]) for i in range(3)))
    return dict(ports={p: len(t) for p, t in ports.items()}, apb=apb,
                ram_sha256=_ram(ports["s1"], expected_ram, cpu), devices=_devices(rows, events, io_base))
