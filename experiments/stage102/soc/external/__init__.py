"""Co-simulate the independent verilog-uart receiver and Xumi SoC."""
from pathlib import Path

from experiments.r8.hardware import pins
from experiments.syntax.verify_rtl import run

REVISION = "1b867e53af738e4a8bc7c839ca2f1c07f40382dc"
BENCH = Path(__file__).with_name("bench.v").resolve()
BIT = 4 * 24


def receiver(source):
    if run(source, "git", "rev-parse", "HEAD").strip() != REVISION:
        raise ValueError(f"expected verilog-uart at {REVISION}")
    run(source, "git", "diff", "--exit-code", "HEAD", "--", "rtl/uart_rx.v", "COPYING")
    return source / "rtl/uart_rx.v"


def wires(rows, expected):
    if len(rows) != pins.STEPS + 1 or any(len(row) != len(pins.OUTPUTS) for row in rows):
        raise ValueError(f"incomplete pin trace: {len(rows)} samples")
    edges = {pin: pins.transitions(rows, pin) for pin in pins.OUTPUTS}
    for pin, count in (("fault", 0), ("wd_reset", 2), ("gpio_o", 2), ("gpio_oe", 2), ("done", 1)):
        if len(edges[pin]) != count:
            pins.error(0, pin, f"{count} transitions", edges[pin][:8])
    on, off = edges["wd_reset"]
    enable, release = edges["gpio_oe"]
    done, = edges["done"]
    if off != on + 2 or edges["gpio_o"] != [enable, release] or not off < enable < release < done:
        raise ValueError(f"unexpected watchdog/GPIO/done sequence: {edges}")

    tx = "".join(row[0] for row in rows)
    cursor, starts = 0, []
    for byte in expected:
        pos = tx.find("0", cursor)
        if pos < 15000:
            pins.error(cursor, "uart_tx", f"start after restart for {byte:#04x}", pos)
        starts.append(pos)
        for symbol in "0" + f"{byte:08b}"[::-1] + "1":
            for n in range(pos, pos + BIT):
                if tx[n:n+1] != symbol:
                    pins.error(n, "uart_tx", symbol, tx[n:n+1] or "end of trace")
            pos += BIT
        cursor = pos
    if "0" in tx[cursor:] or release >= starts[0] or len(tx) - max(done, cursor) < pins.TAIL:
        raise ValueError("unexpected GPIO or serial activity, or insufficient final idle time")
    return dict(watchdog=[on, off], gpio=[enable, release], done=done, starts=starts)


def stream(lines, expected):
    payload = bytearray()
    transfers, held = [], []
    for step, line in zip(range(5, pins.STEPS + 1, 4), lines, strict=True):
        prefix, sample, bits = line.split()
        if (prefix != "RX" or int(sample) != step or len(bits) != 13
                or set(bits) - {"0", "1"} or bits[:2] != "00"):
            raise ValueError(f"receiver error or invalid trace at step {step}: {line}")
        busy, valid, ready = map(int, bits[2:5])
        byte = int(bits[5:], 2)
        if (held and (not valid or byte != held[0])) or ready != (len(held) == 2):
            raise ValueError(f"unstable or mistimed AXI stream at step {step}: {line}")
        if valid and ready:
            if len(payload) >= len(expected) or byte != expected[len(payload)]:
                raise ValueError(f"unexpected AXI stream byte at step {step}: {byte:#04x}")
            transfers.append(step)
            payload.append(byte)
            held.clear()
        elif valid:
            held.append(byte)
    if held or busy or payload != expected:
        raise ValueError(f"receiver did not drain: {payload.hex()}, expected {expected.hex()}")
    return dict(bytes_hex=payload.hex(), transfers=transfers, stalled_edges=2*len(transfers))


def replay(work: Path, design: Path, expected: bytes, source: Path, *, monitor=None) -> dict:
    if len(expected) != 5:
        raise ValueError("expected a five-byte firmware report")
    uart = receiver(source)
    run(work, "iverilog", "-g2001", "-tnull", "-s", "station", design)
    extra = ["-DWITH_MONITOR", *monitor] if monitor is not None else []
    run(work, "iverilog", "-g2001", "-s", "bench", "-o", "loop.vvp", *extra, design, uart, BENCH)
    lines = run(work, "vvp", "loop.vvp", timeout=180).splitlines()
    if not lines or lines[-1] != "PASS":
        raise ValueError("missing completion marker in mixed RTL run")
    result = wires([s[2:] for s in lines if s.startswith("P ")], expected)
    result.update(stream([s for s in lines if s.startswith("RX ")], expected))
    if monitor is not None:
        result["monitor"] = [s for s in lines if s.startswith("NODE ")]
    return dict(revision=REVISION, **result)
