"""Decode the externally visible digital contract independently of CPU execution."""

from hashlib import sha256

INPUTS = dict(sys_clk=1, io_clk=1, rst_n=1, gpio_i=1)
OUTPUTS = dict(uart_tx=1, gpio_o=1, gpio_oe=1, wd_reset=1, done=1, fault=1)
TOP = "R8Top"

STEPS = 24_000  # Equal 20 ns intervals after one reset observation at step zero.
TAIL = 2 * 1200
BIT = 4 * 25
MESSAGE = b"R8\n"


def testbench():
    declarations = "\n    ".join(f"wire {k};" for k in OUTPUTS)
    connections = ", ".join(f".{k}({k})" for k in INPUTS | OUTPUTS)
    outputs = ", ".join(OUTPUTS)
    # Hold reset for one system period after first creating an explicit falling
    # edge. Release it between clocks. All subsequent simultaneous edges share
    # one assignment, and each sample is taken after combinational settling.
    return f"""`timescale 1ns/1ps
module tb;
    reg sys_clk, io_clk, rst_n;
    {declarations}
    wire gpio_i;
    assign gpio_i = gpio_o & gpio_oe;
    {TOP} dut({connections});
    integer step;
    initial begin
        {{sys_clk, io_clk, rst_n}} = 3'b001;
        #20; rst_n = 0;
        #1; $display("%b", {{{outputs}}});
        #39; rst_n = 1;
        for (step=1; step<={STEPS}; step=step+1) begin
            #19;
            {{sys_clk, io_clk}} = {{!sys_clk, step[0] ? !io_clk : io_clk}};
            #1;
            $display("%b", {{{outputs}}});
        end
        $display("PASS");
    end
endmodule
"""


def error(step, pin, expected, got):
    raise ValueError(f"event {step} {pin}: expected {expected}, got {got}")


def transitions(rows, pin):
    index = tuple(OUTPUTS).index(pin)
    edges = []
    previous = "1" if pin == "uart_tx" else "0"
    for step, state in enumerate(rows):
        value = state[index]
        if value == previous:
            continue
        if value not in "01":
            error(step, pin, "known bit", value)
        if not step:
            error(step, pin, "reset "+previous, value)
        if step % (4 if pin == "uart_tx" else 2) != 1:
            error(step, pin, "stable away from rising clock", value)
        edges.append(step)
        previous = value
    return edges


def frames(tx):
    first = []
    cursor = 0
    for byte in MESSAGE:
        start = tx.find("0", cursor)
        if start < 0:
            error(cursor, "uart_tx", f"byte {byte:#04x}", "no start")
        first.append(start)
        bits = "0" + f"{byte:08b}"[::-1] + "1"
        for bit in bits:
            for step in range(start, start+BIT):
                if tx[step:step+1] != bit:
                    error(step, "uart_tx", bit, tx[step:step+1] or "incomplete frame")
            start += BIT
        cursor = start
    extra = tx.find("0", cursor)
    if extra >= 0:
        error(extra, "uart_tx", "idle after three frames", 0)
    return first, cursor


def inspect(text):
    lines = text.splitlines()
    if not lines or lines[-1] != "PASS" or len(lines) != STEPS+2:
        raise ValueError(f"incomplete replay: {len(lines)} lines, expected {STEPS+2} ending PASS")
    rows = lines[:-1]
    for step, row in enumerate(rows):
        if len(row) != len(OUTPUTS):
            error(step, "width", len(OUTPUTS), len(row))
    edges = {pin: transitions(rows, pin) for pin in OUTPUTS}
    for pin, count in (("fault", 0), ("wd_reset", 2), ("gpio_o", 2), ("gpio_oe", 2), ("done", 1)):
        changes = edges[pin]
        if len(changes) != count:
            error(changes[count] if len(changes) > count else STEPS, pin, f"{count} edges", changes[:8])
    wd_on, wd_off = edges["wd_reset"]
    if wd_off != wd_on+2:
        error(min(wd_off, wd_on+2), "wd_reset", "one system cycle", [wd_on, wd_off])
    enable, release = edges["gpio_oe"]
    if edges["gpio_o"] != [enable, release]:
        error(min(enable, edges["gpio_o"][0]), "gpio_o", [enable, release], edges["gpio_o"])
    starts, uart_end = frames("".join(row[0] for row in rows))
    done, = edges["done"]
    if not (wd_off < enable < release < min(done, starts[0])):
        error(enable, "gpio_oe", "after watchdog, before done and UART", [wd_off, enable, release, done, starts[0]])
    settled = max(uart_end, done)
    if STEPS+1-settled < TAIL:
        error(STEPS, "idle", f"at least {TAIL} half cycles", STEPS+1-settled)
    return dict(trace_sha256=sha256(text.encode()).hexdigest(), observations=len(rows),
                watchdog=[wd_on, wd_off], gpio=[enable, release], done=done, starts=starts,
                bytes_hex=MESSAGE.hex(), idle_half_cycles=STEPS+1-settled)
