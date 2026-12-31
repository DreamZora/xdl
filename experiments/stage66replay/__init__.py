"""Recovered package pins and an event oracle independent of the device mapper."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import re

from xumi_tools.coverage import require
from ..evidence import read_json
from ..ram_evidence import RAM_1_0_0
from ..stage64ram import INPUTS, OUTPUTS, WARMUP, encode, vectors
from ..stage66route import PCF, SEEDS

HERE = Path(__file__).resolve().parent
ARCHIVE_REVISION = "9acee362a4c34d7723d8a85b9f8365f05d5112f70197fcb301d8318eff19d9d1"
PORTS = dict(RCLK=1, WCLK=1, RE=1, RCLKE=1, RADDR=11, WE=1, WCLKE=1,
             MASK=16, WADDR=11, WDATA=16, RDATA=16)


def socket():
    text = PCF.read_bytes()
    require(sha256(text).hexdigest() == "d6ca86ca870e60b1b870550b6c38f2732a44313b471b4a6051303dcef90e0299",
            "different TQ144 test fixture")
    pins = dict(re.findall(r"^set_io (\S+) (\d+)$", text.decode(), re.M))
    names = {k if n == 1 else f"{k}[{i}]"
             for k, n in (INPUTS | OUTPUTS).items() for i in range(n)}
    require(pins.keys() == names and len(set(pins.values())) == 65, "incomplete pin table")
    return pins


def stimulus():
    rows, counts = vectors()
    logical = sha256(encode(rows).encode()).hexdigest()
    ref = read_json(RAM_1_0_0, "experiments/stage64ram/results.json")
    require(logical == ref["logical"] and counts == ref["counts"] and len(rows) == 21248,
            "64e event contract changed")
    return rows, dict(logical=logical, counts=counts)


def word(pins):
    return "".join(f"{pins[key]:0{width}b}" for key, width in INPUTS.items())


def bench(ram):
    """Read only the pin table for connections. Inspect internal ports without driving them."""
    pins = socket()
    declarations = [f"    wire [{n-1}:0] {key};" for key, n in (INPUTS | OUTPUTS).items()]
    links = ", ".join(f".pin_{pin}({signal})" for signal, pin in pins.items())
    inputs, outputs = ", ".join(INPUTS), ", ".join(OUTPUTS)
    ports = ", ".join(f"dut.{ram}.{k}" for k in PORTS)
    return "\n".join(["module tb;", *declarations, f"""    reg [{sum(INPUTS.values())-1}:0] drive;
    integer fd, step;
    assign {{{inputs}}} = drive;
    Chip dut({links});
    initial begin
        fd = $fopen("stimulus.txt", "r");
        step = 0;
        while ($fscanf(fd, "%b", drive) == 1) begin
            #2;
            step = step + 1;
            $display("%0d %b %b %b", step, {{{inputs}}}, {{{outputs}}}, {{{ports}}});
        end
    end
endmodule
"""])


def split(bits, widths):
    require(len(bits) == sum(widths.values()) and not set(bits) - set("01xz"), "invalid trace")
    result = {}
    for key, n in widths.items():
        result[key], bits = bits[:n], bits[n:]
    return result


def packed(n):
    # 256 x 16 uses the bit-reversed lane numbering of ice40/brams_map.v.
    return sum(((n >> int(f"{i:04b}"[::-1], 2)) & 1) << i for i in range(16))


def expected(rows, fault, counts):
    """Track the registered write independently from the architectural read_old array."""
    ram = [0] * 256  # Confirmed in the unpacked configuration only.
    pending = raw = observed = previous = None
    level = 0
    for step, row in enumerate(rows, 1):
        pins = row["inputs"]
        edge = pins["rx_clk"] and not level
        level = pins["rx_clk"]
        address = pins["address"]
        if edge:
            require(previous and all(previous["inputs"][k] == pins[k]
                                      for k in INPUTS if not k.endswith("_clk")),
                    f"unstable input on edge {step}")
            counts["rx_edges"] += 1
            bypass = pending is not None and pending[0] == address
            if pins["read_en"]:
                raw = ram[address] & (0x5555 if fault else 0xffff)
                counts["reads"] += 1
                counts["collisions"] += bypass
            if pins["rx_rst"]:
                observed = 0
            elif pins["read_en"]:
                observed = pending[1] if bypass else packed(raw)
                counts["forwarded"] += bypass
            if pending:
                ram[pending[0]] = packed(pending[1])
                counts["writes"] += 1
                if pins["rx_rst"]:
                    counts["prior_write_at_reset"] += 1
            before = previous["expect"]
            accept = not pins["rx_rst"] and pins["take"] and before["pending"]
            pending = (before["cursor"], pins["sample"]) if accept else None
        ports = dict(RCLK=level, WCLK=level, RADDR=address, RCLKE=pins["read_en"],
                     RE=1, WE=1, WCLKE=int(bool(pending)), MASK=0 if pending else 65535,
                     RDATA=raw)
        if pending:
            ports.update(WADDR=pending[0], WDATA=packed(pending[1]))
        previous = row
        expected_outputs = dict(row["expect"], observed=observed)
        require(fault or expected_outputs == row["expect"], f"oracle disagreement at {step}")
        yield step, word(pins), expected_outputs, ports
    require(not pending, "last physical write was not exercised")


def bits(value, width):
    return "x" * width if value is None else f"{value:0{width}b}"


def compare(rows, trace, fault=False):
    """Compare all specified bits, including before both resets are sampled."""
    cold, first = [], None
    counts = Counter()
    errors = sweep_errors = checked = 0
    for entry, line in zip(expected(rows, fault, counts), trace.splitlines(), strict=True):
        step, inputs, outputs, ports = entry
        seq, drive, response, ram = line.split()
        require(seq == str(step) and drive == inputs, f"input mismatch at {step}")
        actual, block = split(response, OUTPUTS), split(ram, PORTS)
        for key, value in ports.items():
            # In 512 x 8 mode only the even output lanes can be unknown at power-up.
            data = "0x" * 8 if fault and key == "RDATA" and value is None else bits(value, PORTS[key])
            require(block[key] == data, f"RAM {key} mismatch at {step}")
        for key, value in outputs.items():
            if value is None:
                require(step <= WARMUP, f"unexpected unknown at {step} on {key}")
            else:
                require(actual[key] == bits(value, OUTPUTS[key]), f"pin {key} mismatch at {step}")
                checked += OUTPUTS[key]
        if step <= WARMUP:
            cold.append(dict(event=step, pins=response,
                             logical="".join(bits(outputs[k], n) for k, n in OUTPUTS.items())))
        old = rows[step-1]["expect"]["observed"]
        if outputs["observed"] != old:
            require(fault, f"unexpected output difference at {step}")
            errors += 1
            if step > len(rows) - 4*256 and step % 4 == 2:
                sweep_errors += 1
            if not first:
                first = dict(event=step, expected=old, actual=int(actual["observed"], 2))
    require(bool(first) == fault and (not fault or sweep_errors == 256), "inactive fault")
    return dict(events=len(rows), cold=cold, checked_pin_bits=checked, physical=dict(counts),
                changed_events=errors, changed_sweep_words=sweep_errors, first=first,
                trace_sha256=sha256(trace.encode()).hexdigest())
