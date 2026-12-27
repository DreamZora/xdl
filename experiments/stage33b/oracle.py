"""Expectations from the external register and pin contract. No implementation trace as input."""

import json


STEPS = 1840
MESSAGE = b"R8\n"
SIGNALS = ("gpio", "sampled", "tx_ready", "uart_tx", "done", "fault", "wd_reset", "cause")
PINS = (87, 88, 90, 91, 94, 95, 96, 97)
# 0 = serial, 1 = GPIO, 2 = watchdog, 3 = outcome. No writes at other times.
WRITES = {
    11: (1, 3), 14: (1, 2), 16: (1, 0), 17: (3, 1), 18: (3, 2),
    19: (0, 256), 20: (0, 0), 21: (0, 255), 24: (2, 165),
    58: (2, 165), 62: (3, 3), 63: (1, 4), 64: (1, 3),
    66: (3, 1), 67: (3, 2), 70: (2, 0), 72: (2, 165), 75: (2, 164),
    137: (3, 1), 150: (0, 0x52), 151: (0, 0x38), 152: (0, 0x0a),
    153: (0, 256), 162: (3, 1),
}


def stimulus():
    for step in range(STEPS):
        active = 4 <= step < 45 or 50 <= step < 1800
        external = "0"
        if 9 <= step <= 11 or step == 64:
            external = "1"
        if 12 <= step <= 16 or 65 <= step <= 137:
            external = "z"
        select, data = WRITES.get(step, (0, 0))
        yield int(active), int(step in WRITES), select, data, external


def serial(step):
    # First word written half a system cycle before the I/O edge. Two destination
    # samples convey its presence, then a queue write and an idle launch take two more.
    if 26 <= step < 45:
        return 0
    if 156 <= step < 1656:
        frame, bit = divmod((step - 156) // 50, 10)
        return (0, *((MESSAGE[frame] >> i) & 1 for i in range(8)), 1)[bit]
    return 1


def pad(s):
    return int(11 <= s < 16 or 64 <= s < 137), int(11 <= s < 14 or 64 <= s < 137)


def expected():
    # P before sys edge, S just after sys edge, I after the I/O half-cycle.
    previous, sampled = 0, 0
    for step, (active, _, _, _, ext) in enumerate(stimulus()):
        if not active:
            previous = sampled = 0
        for phase in ("PSXRI" if step == 12 else "PSI"):
            s = step - int(phase == "P")
            io = step - int(phase != "I")
            drive, high = pad(s)
            level = str(int(high)) if drive else ext
            if phase == "X":
                level = "x"  # External low and internal high between sampling edges.
            if phase == "P":
                before = level
            if phase == "S" and active:
                previous, sampled = int(before), previous
            ready = active and (8 <= s < 45 or 54 <= s < 1800)
            done = active and (17 <= s < 45 or 66 <= s < 137 or 162 <= s < 1800)
            fault = active and (18 <= s < 45 or 67 <= s < 137)
            tx = serial(io) if active else 1
            row = (sampled, ready, tx, done, fault, s == 136, active and s >= 136)
            yield step, phase, level + "".join(str(int(v)) for v in row)


def prepare(work):
    lines = [f"{rst} {wr} {sel:02b} {data:09b} {ext}\n" for rst, wr, sel, data, ext in stimulus()]
    (work / "stimulus.txt").write_text("".join(lines))
    rows = {}
    for step, phase, bits in expected():
        rows[step, phase] = bits
    events = []
    for step, (rst_n, wr, sel, data, _) in enumerate(stimulus()):
        for phase in "PSI":
            levels = rows[step, phase]
            # The pad has the old level at the sampling edge. It settles after the write.
            pin = rows[step, "P" if phase == "S" else phase][0]
            inputs = dict(sys_clk=int(phase == "S"), io_clk=(step + int(phase == "I")) % 2,
                          rst_n=rst_n, wr=wr, sel=sel, data=data, gpio_i=int(pin == "1"))
            expect = {key: int(bit) for key, bit in zip(SIGNALS[1:], levels[1:], strict=True)}
            expect["gpio_oe"], expect["gpio_o"] = pad(step - int(phase == "P"))
            events.append(json.dumps(dict(inputs=inputs, expect=expect)) + "\n")
    (work / "events.jsonl").write_text("".join(events))


def check(text):
    lines = text.splitlines()
    if len(lines) != 3 * STEPS + 3 or lines[-1] != f"END {STEPS}":
        raise ValueError("missing observations or incomplete simulator exit")
    for line, (step, phase, bits) in zip(lines[:-1], expected(), strict=True):
        number, label, actual = line.split()
        if number != str(step) or phase != label or len(actual) != len(SIGNALS):
            raise ValueError(f"bad observation at {step} {phase}: {line}")
        for pin, name, want, got in zip(PINS, SIGNALS, bits, actual, strict=True):
            if want != got:
                return dict(step=step, phase=phase, pin=pin, signal=name, expected=want, actual=got)
    return None


def receive(trace):
    """Find start edges after reset, then sample 8N1 frames at bit centers."""
    levels = [line.split()[2][3] for line in trace.splitlines() if " I " in line]
    payload = bytearray()
    starts = []
    cursor = 50
    while cursor < len(levels):
        if levels[cursor] == "1":
            cursor += 1
            continue
        starts.append(cursor)
        bits = levels[cursor+25:cursor+500:50]
        if len(bits) != 10 or bits[0] != "0" or bits[-1] != "1":
            raise ValueError(f"8N1 framing at step {cursor}")
        payload.append(int("".join(reversed(bits[1:9])), 2))
        cursor += 500
    if payload != MESSAGE:
        raise ValueError(f"wrong payload {payload!r}")
    return dict(starts=starts, payload_hex=payload.hex())
