"""Run the emitted MCU interactively. The external GPIO load sees the previous settled pins."""
from contextlib import contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
import json
from subprocess import PIPE, Popen
from tempfile import TemporaryFile

from . import firmware
from .firmware import check
from .firmware.audit import counterexamples, physical_writes
from .generate import PROBES
from .hardware import pins


@contextmanager
def events(compiler, work, args, record=None):
    """Send one instant at a time, checking event numbers and the terminal summary."""
    with TemporaryFile("w+") as errors, Popen(
        [compiler, *args, "--events", "-"], cwd=work, stdin=PIPE, stdout=PIPE,
        stderr=errors, text=True
    ) as proc:
        count = 0

        def sample(inputs):
            nonlocal count
            proc.stdin.write(json.dumps({"inputs": inputs}) + "\n")
            proc.stdin.flush()
            line = proc.stdout.readline()
            if not line:
                errors.seek(0)
                raise ValueError(f"event {count}: compiler exited: {errors.read()}")
            result = json.loads(line)
            count += 1
            if result.get("event") != count:
                raise ValueError(f"unexpected event reply {result}")
            if record:
                record.write(json.dumps({"inputs": inputs, "expect": result["after"]},
                                        separators=(",", ":")) + "\n")
            return result["after"]

        try:
            yield sample
            proc.stdin.close()
            summary = json.loads(proc.stdout.readline())
            if (proc.wait(timeout=20) != 0 or proc.stdout.read() or
                    summary != dict(status="ok", engine="interpreter", events=count, checked=0)):
                raise ValueError(f"unexpected events summary {summary}")
        finally:
            if proc.poll() is None:
                proc.kill()


def clock(n, shifted):
    # Each step represents 20 ns. On the second run the serial clock is
    # phase-shifted and held low during all three CPU writes to the FIFO.
    if shifted and 8400 <= n < 10800:
        return 0
    return ((n + int(not shifted)) // 2) % 2


def words(memory):
    return b"".join(v.to_bytes(4, "little") for v in memory)


def write_history(pre, *, reset_edges=()):
    """Reconstruct physical writes from snapshots before system rising edges."""
    shadow = bytearray(firmware.data())
    enables = [0, 0]
    for n, p in physical_writes(pre, reset_edges=reset_edges):
        offset = p["grant_addr"] - firmware.DATA
        if offset % 4 or not 0 <= offset <= len(shadow)-4 or not 1 <= p["wr_strb"] <= 15:
            raise ValueError(f"sample {n}: illegal RAM write")
        for lane in range(4):
            if p["wr_strb"] >> lane & 1:
                shadow[offset+lane] = p["wr_data"] >> (8*lane) & 255
                enables[p["grant_dma"]] += 1
    return shadow, enables


def memory_check(pre, ram, rom):
    """Compare every location against the R8 boot image and independent copy."""
    shadow, enables = write_history(pre)
    if enables[1] != firmware.LENGTH:
        raise ValueError(f"DMA wrote {enables[1]} enabled bytes")
    for label, observed, expected in (("write history", shadow, firmware.expected()),
                                      ("RAM scan", ram, shadow), ("ROM scan", rom, firmware.image())):
        if observed != expected:
            index = next((i for i, (a,b) in enumerate(zip(observed, expected)) if a != b),
                         min(len(observed), len(expected)))
            raise ValueError(f"{label}: mismatch at offset {index:#x}")
    return dict(cpu_bytes=enables[0], dma_bytes=enables[1],
                ram_sha256=sha256(ram).hexdigest(), rom_sha256=sha256(rom).hexdigest())


def serial_check(lines, shifted):
    """Decode actual line levels in peripheral-clock time, including every bit boundary."""
    previous = 1
    ticks = []
    for n, value in enumerate(lines):
        rising = n and clock(n, shifted) and not clock(n-1, shifted)
        if rising:
            ticks.append((n, value))
        elif previous != value:
            raise ValueError(f"UART changed off edge at {n}")
        previous = value
    cursor, starts, data = 0, [], []
    while cursor < len(ticks):
        if ticks[cursor][1]:
            cursor += 1
            continue
        starts.append(ticks[cursor][0])
        frame = []
        for _ in range(10):
            chunk = ticks[cursor:cursor+25]
            if len(chunk) != 25 or any(v != chunk[0][1] for _,v in chunk):
                raise ValueError(f"bad UART symbol after event {starts[-1]}")
            frame.append(chunk[0][1])
            cursor += 25
        if frame[0] or not frame[-1]:
            raise ValueError(f"bad UART framing after event {starts[-1]}")
        data.append(sum(bit << i for i, bit in enumerate(frame[1:9])))
    if bytes(data) != firmware.TX:
        raise ValueError(f"serial stream {bytes(data).hex()} expected {firmware.TX.hex()}")
    if shifted and starts[0] < 10800:
        raise ValueError("sent data while the peripheral clock was stopped")
    return dict(bytes_hex=bytes(data).hex(), starts=starts, io_edges=len(ticks))


@dataclass
class Capture:
    pre: list = field(default_factory=list)
    external: list = field(default_factory=list)
    ram: list = field(default_factory=list)
    rom: list = field(default_factory=list)


def capture(compiler, work, args, *, shifted=False, record=None):
    trace = Capture()
    widths = pins.OUTPUTS | PROBES
    pad = 0
    with events(compiler, work, args, record) as sample:
        def apply(sys, io, release, scan=None):
            nonlocal pad
            row = sample(dict(sys_clk=sys, io_clk=io, rst_n=release, gpio_i=pad,
                              scan=int(scan is not None), scan_addr=scan or 0))
            if row.keys() != widths.keys() or any(not isinstance(v, int) or not 0 <= v < 1 << widths[k]
                                                   for k, v in row.items()):
                raise ValueError(f"unexpected or unknown output at sample {len(trace.external)}")
            pad = row["gpio_o"] if row["gpio_oe"] else 0
            return row

        if shifted:
            # Partial release, immediate asynchronous assertion with both
            # clocks stopped, then a clean epoch for the same firmware.
            for inputs in [(0,0,0), (1,1,1), (1,1,0), (0,0,0)]:
                row = apply(*inputs)
                if any(row[k] for k in ("retire", "push", "wd_reset", "gpio_oe", "done", "fault")) or not row["uart_tx"]:
                    raise ValueError("activity during interrupted release")
        for n in range(pins.STEPS + 1):
            row = apply(n & 1, clock(n, shifted), int(n > 0))
            trace.external.append("".join(str(row[k]) for k in pins.OUTPUTS))
            if n % 2 == 0:
                trace.pre.append(row)
        for address in range(256):
            row = apply(0, 0, 1, address)
            trace.ram.append(row["probe_ram"])
            trace.rom.append(row["probe_rom"])
    return trace


def inspect(trace, mode, *, shifted=False):
    summary = check.audit(trace.pre)
    expected = 4 if mode == "handoff" else 1
    if summary["source_stores"] != expected:
        raise ValueError(f"{mode}: source write count {summary['source_stores']}")
    samples = trace.external
    if len(samples) != pins.STEPS+1 or any(state != "100010" for state in samples[-2400:]):
        raise ValueError("short or unstable end of trace")
    report = dict(firmware=summary, memory=memory_check(trace.pre, words(trace.ram), words(trace.rom)),
                  uart=serial_check([int(row[0]) for row in samples], shifted))
    if shifted:
        if not all(8400 <= 2*n < 10800 for n in summary["push_at"]):
            raise ValueError("queue writes not covered by stopped-clock interval")
    else:
        report["pins"] = pins.inspect("\n".join(samples + ["PASS", ""]))
        report["counterexamples"] = counterexamples(trace.pre)
    return report
