"""End-to-end poll.S checks using only captured pins and reviewed firmware words."""
from itertools import zip_longest
from struct import unpack_from

from ..axi_lite import protocol
from . import bridge, firmware, i2c, spi, uart

ROM, EXIT = 0x80000000, 0x80000400
EXTRAS = dict(basic=0, full=0, moved=0, scale=76, scale_plus=77)


def _equal(label, got, want):
    if got != want:
        raise ValueError(f"{label}: expected {want}, got {got}")


def _compare(label, got, want):
    for i, (actual, expected) in enumerate(zip_longest(got, want), 1):
        _equal(f"{label} transfer {i}", actual, expected)


def _transactions(port, rows):
    """Reassemble AW and W by handshake, then attach the matching B or R."""
    prefix = port + "_"

    def local(pins):
        return {p.removeprefix(prefix): v for p, v in (pins or {}).items() if p.startswith(prefix)}

    trace = [(dict(local(ins), rst=ins["rst"]), local(after), local(before))
             for ins, after, before in rows]
    protocol.check(trace, single=True)
    pending = {}
    for n, (ins, _, before) in enumerate(trace[1:], 2):
        pins = ins | before
        for ch, fields in protocol.PAYLOAD.items():
            if not (pins[ch+"valid"] and pins[ch+"ready"]):
                continue
            if ch not in ("r", "b"):
                pending.update({p: pins[p] for p in fields})
                continue
            if ch == "r":
                prot = pending["arprot"]
                if prot not in (0, 4):
                    raise ValueError(f"sample {n} {port}: unexpected ARPROT {prot}")
                yield "F" if prot else "R", pending["araddr"], 0, pins["rdata"], pins["rresp"]
            else:
                _equal(f"sample {n} {port} awprot", pending["awprot"], 0)
                yield "W", pending["awaddr"], pending["wstrb"], pending["wdata"], pins["bresp"]
            pending.clear()


def _cpu(rows, full, base):
    """The only legal extra commits are poll retries and the final stop loop."""
    image = firmware.expected(full, base)
    stop = len(image)//4 - 1
    # First instruction index of each poll body, mask and success value.
    polls = {12: (1, 1), 22: (2, 2), 47: (1, 1), 59: (1, 0)}
    if full:
        polls.update({69: (1, 1), 82: (1, 1)})
    visits = dict.fromkeys(polls, 0)
    reads = {6: EXIT+4, 12: base+8, 22: base+8, 28: base+4, 35: base+0x14,
             47: base+0x3C, 53: base+0x38, 59: base+0x3C,
             69: base+0x44, 75: base+0x48, 82: base+0x54}
    transfers = []
    index = count = 0
    exit_at = None
    for n, (_, after, old) in enumerate(rows, 1):
        if after["fault"] or (old and old["fault"]):
            raise ValueError(f"sample {n}: CPU fault")
        if n == 1 or not old["retire"]:
            continue
        count += 1
        pc = ROM + index*4
        insn = unpack_from("<I", image, index*4)[0]
        _equal(f"sample {n} commit {count}", (old["pc"], old["insn"]), (pc, insn))
        transfers.append(("F", pc, 0, insn, 0))
        rd, wr = old["rmask"], old["wmask"]
        addr, data = old["mem_addr"], old["mem_data"]
        if insn & 127 == 3:
            _equal(f"sample {n} load", (addr, rd, wr, old["rd_data"]), (reads[index], 15, 0, data))
            transfers.append(("R", addr, 0, data, 0))
        elif insn & 127 == 35:
            mask = 1 << (addr % 4) if (insn >> 12) & 7 == 0 else 15
            _equal(f"sample {n} store", (rd, wr), (0, mask))
            transfers.append(("W", addr & ~3, mask, data, 0))
            if index == stop - 1:
                _equal(f"sample {n} EXIT", (addr, data), (EXIT, 1))
                exit_at = n
        elif rd or wr:
            raise ValueError(f"sample {n}: spurious memory commit")
        if index in polls:
            visits[index] += 1
            mask, want = polls[index]
            ready = data & mask == want
        if index == 7:
            index = 10  # scratch signature matched
        elif index-2 in polls and ready:
            index += 4  # skip retry path and failure jump
        elif index-4 in polls:
            index -= 4
        elif index != stop:
            index += 1
        _equal(f"sample {n} next PC", old["next_pc"], ROM + 4*index)
    if not exit_at or not all(1 <= n <= 16 for n in visits.values()):
        raise ValueError(f"incomplete polling program: exit={exit_at}, visits={visits}")
    return transfers, dict(commits=count, exit_at=exit_at, polls=list(visits.values()))


def _accesses(rows):
    for n, (_, _, pins) in enumerate(rows[1:], 2):
        if not (pins["psel"] and pins["penable"]):
            continue
        _equal(f"sample {n} APB ready", pins["pready"], 1)
        _equal(f"sample {n} APB protection", pins["pprot"], 0)
        write = pins["pwrite"]
        yield n, ("W" if write else "R", pins["paddr"], pins["pstrb"],
                  pins["pwdata" if write else "prdata"], 2*pins["pslverr"])


def _pins(rows, events, base, full):
    """Measure board outputs against APB completion edges and independent peers."""
    writes = [(addr-base, mask, data) for _, (op, addr, mask, data, _) in events if op == "W"]
    want = [(0, 1, 0x41), (0x10, 15, 0x123), (0x10, 2, 0x5A00), (0x24, 15, 3),
            (0x20, 15, 1), (0x34, 15, 64), (0x30, 15, 1), (0x30, 15, 0), (0x3C, 15, 1)]
    if full:
        want.extend([(0x40, 15, 0xA6), (0x50, 15, 0xA5), (0x60, 15, 256),
                     (0x64, 15, 0x5A), (0x60, 15, 0)])
    _compare("APB writes", writes, want)
    times = [n for n, (op, *_) in events if op == "W"]
    tx, first, second, _, pwm, _, enable, disable, clear = times[:9]
    _equal("UART TX", uart.decode(rows), [0x41])
    rx = [pins["rx"] for pins, _, _ in rows]
    start = tx + 17  # sixteen idle clocks before the board sends its reply
    _equal("UART RX", rx[start-1:start+39], uart.frame(0x5A))
    if not all(rx[:start-1] + rx[start+39:]):
        raise ValueError("unexpected RX activity outside reply frame")
    line = [out["tx"] for _, out, _ in rows]
    _equal("UART TX launch", line.index(0) + 1, tx + 1)
    consume = [n for n, (_, addr, _, _, code) in events if addr == base+4 and not code]
    if len(consume) != 1 or consume[0] <= start+40:
        raise ValueError(f"expected one valid UART RX read, got {consume}")
    if not enable + 64 <= disable < clear:
        raise ValueError("timer disabled before expiry or cleared before disable")
    spi_peer, i2c_peer = spi.Peer(), i2c.Peer()
    for n, (pins, out, _) in enumerate(rows, 1):
        _equal(f"sample {n} gpio_in", pins["gpio_in"], 0x35)
        gpio = 0 if n < first else (0x123 if n < second else 0x5A23)
        expected = dict(gpio_out=gpio, pwm=int(n >= pwm and (n-pwm) % 8 < 3),
                        timer_irq=int(enable+64 <= n < clear),
                        uart_irq=int(start+40 <= n < consume[0]))
        if full:
            for peer in (spi_peer, i2c_peer):
                for p, v in peer.inputs().items():
                    _equal(f"sample {n} {p}", pins[p], v)
                peer.step(out)
            expected.update(spi_irq=int(n >= times[9]+34), i2c_irq=int(n >= times[10]+64),
                            wd_reset=0, wd_cause=0)
        for p, v in expected.items():
            _equal(f"sample {n} {p}", out[p], v)
    reads = []
    for n, (op, addr, _, data, code) in events:
        if op != "R" or code:
            continue
        offset = addr-base
        values = {4: 0x5A, 8: 1+2*int(start+40 < n <= consume[0]), 0x14: 0x35,
                  0x38: (n-enable-1) % 64, 0x3C: int(enable+64 < n <= clear)}
        if full:
            values.update({0x44: 1 if n > times[9]+34 else 2, 0x48: 0x3C,
                           0x54: 1 if n > times[10]+64 else 4})
        _equal(f"sample {n} APB read {addr:#x}", data, values.get(offset))
        reads.append(offset)
    _compare("single reads", [a for a in reads if a not in (8, 0x3C, 0x44, 0x54)],
             [4, 0x14, 0x38] + ([0x48] if full else []))
    report = dict(tx_at=tx, rx_at=start, read_at=consume[0], gpio_at=[first, second],
                  pwm_at=pwm, pwm_periods=(len(rows)-pwm+1)//8, timer_at=enable,
                  timer_irq_at=enable+64, clear_at=clear)
    if full:
        _equal("SPI frame", (spi_peer.active, spi_peer.received), (False, [0xA6]))
        _equal("I2C frame", (i2c_peer.starts, i2c_peer.stops, i2c_peer.received,
                            i2c_peer.stretched), (1, 1, [0xA5], 6))
        report.update(spi=spi_peer.received, i2c=i2c_peer.received, stretch=i2c_peer.stretched,
                      watchdog_at=times[-3:])
    return report


def audit(name, rows):
    """Compare all five AXI ports, APB, instruction commits and package pins."""
    _equal("reset", [i for i, (pins, _, _) in enumerate(rows, 1) if pins["rst"]], [1])
    full = name != "basic"
    base = 0x2000 if name == "moved" else 0x1000
    apb = bridge.check_apb(rows)
    _equal("APB errors", apb["errors"], 2)
    events = list(_accesses(rows))
    axi = {p: list(_transactions(p, rows)) for p in ("m0", "m1", "s0", "s1", "s2")}
    commits, report = _cpu(rows, full, base)
    _compare("m0", axi["m0"], commits)
    _compare("ROM", axi["s0"], (t for t in commits if t[0] == "F"))
    ram = [("W", EXIT+4, 15, 0x321, 0), ("R", EXIT+4, 0, 0x321, 0), ("W", EXIT, 15, 1, 0)]
    _compare("RAM", axi["s1"], ram)
    _compare("CPU RAM", (t for t in commits if t[0] != "F" and t[1] >= ROM), ram)
    _compare("s2 to APB", axi["s2"], (t for _, t in events))
    extra = [(base + 0x70 + 16*i, 0x5A000001+i) for i in range(EXTRAS[name])]
    peer = [("R", 0x3000-base, 0, 0, 3), ("R", base+0xF00, 0, 0, 2),
            ("W", base+0x24, 1, 7, 2)]
    peer.extend(("W", a, 15, v, 0) for a, v in extra)
    peer.extend(("R", a, 0, v, 0) for a, v in reversed(extra))
    _compare("m1", axi["m1"], peer)
    # Only the test master touches the extra slots or requests an error.
    cpu_io = []
    test_io = []
    for n, t in events:
        if not t[4] and base <= t[1] < base+0x70:
            cpu_io.append((n, t))
        else:
            test_io.append(t)
    _compare("CPU APB", (t for _, t in cpu_io), (t for t in commits if t[1] < ROM))
    _compare("test APB", test_io, peer[1:])
    pins = _pins(rows, cpu_io, base, full)
    return dict(samples=len(rows), ports={p: len(v) for p, v in axi.items()}, apb=apb,
                extras=len(extra), pins=pins, **report)
