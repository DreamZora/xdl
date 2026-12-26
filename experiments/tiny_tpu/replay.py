"""Common interpreter and hardware replay for tiny-tpu units and complete designs."""
from hashlib import sha256
import json

from ..stage6a.oracle import _check
from ..stage7a.runner import invoke, success
from ..syntax.verify_rtl import check_language, run, write_dut, yosys_read

TARGETS = ("sv", "v", "rtlil", "gates")


def interpret(work, command, rows, fault):
    text = "".join(json.dumps(row, separators=(",", ":")) + "\n" for row in rows)
    (work / "events.jsonl").write_text(text)
    proc = invoke(work, command, "--events", "events.jsonl", "--batch-size", "7")
    lines = proc.stdout.splitlines()
    if fault:
        event, pin, want, got = fault
        detail = f"E_MISMATCH: event {event} signal={pin} expected={want} actual={got} inputs="
        if (proc.returncode != 1 or len(lines) != event - 1 or detail not in proc.stderr
                or not proc.stderr.startswith(command[1] + ":")):
            raise ValueError(f"expected {detail}, got {proc.stderr}")
        _check(proc.stderr.split(detail)[1].split(" in ")[0], rows[event-1]["inputs"], "first fault")
    else:
        success(proc)
        if len(lines) != len(rows) + 1:
            raise ValueError("missing or extra events")
        _check(lines.pop(), dict(events=len(rows), checked=len(rows),
                                 status="ok", engine="interpreter"), "completion")
    for i, line in enumerate(lines, 1):
        _check(line, dict(event=i, after=rows[i-1]["expect"]), f"event {i}")
    return dict(vectors_sha256=sha256(text.encode()).hexdigest(), matched=len(lines),
                trace_sha256=sha256(proc.stdout.encode()).hexdigest())


def stimulus(top, rows, inputs, outputs):
    if not rows or rows[0]["inputs"]["clk"] or rows[0]["inputs"]["rst_n"]:
        raise ValueError("the first event must assert reset with the clock low")
    lines = []
    for row in rows:
        pins = row["inputs"]
        if pins.keys() != inputs.keys() or row["expect"].keys() != outputs.keys():
            raise ValueError(f"{top}: missing or extra pins")
        bits = ""
        for key, width in inputs.items():
            if not 0 <= pins[key] < 1 << width:
                raise ValueError(f"{key} outside {width}-bit range")
            bits += f"{pins[key]:0{width}b}"
        lines.append(bits)
    return "\n".join(lines) + "\n"


def bench(top, count, inputs, outputs):
    # Start out of reset so the first assertion is visible even to gate models.
    # Settle data before changing the clock, and sample only after NBA updates.
    declarations = ["module tb;", "logic clk = 0, rst_n = 1, next_clk, next_rst_n;"]
    for pin, width in inputs.items():
        if pin not in ("clk", "rst_n"):
            declarations.append(f"logic [{width-1}:0] {pin};")
    for pin, width in outputs.items():
        declarations.append(f"wire [{width-1}:0] {pin};")
    drive = ", ".join(f"next_{p}" if p in ("clk", "rst_n") else p for p in inputs)
    return "\n".join(declarations) + f"""
{top} dut(.*);
logic [{sum(inputs.values())-1}:0] stimulus [0:{count-1}];
integer i;
initial begin
    $readmemb("stimulus.mem", stimulus);
    #1;
    for (i = 0; i < {count}; i = i + 1) begin
        {{{drive}}} = stimulus[i];
        #1; {{clk, rst_n}} = {{next_clk, next_rst_n}};
        #1; $display("%0d %b", i+1, {{{', '.join(outputs)}}});
    end
    $display("DONE");
end
endmodule
"""


def verify_trace(top, rows, trace, outputs, fault=None):
    lines = trace.splitlines()
    if len(lines) != len(rows) + 1 or lines[-1] != "DONE":
        raise ValueError(f"{top}: incomplete or extra observations")
    first = None
    for i, row in enumerate(rows, 1):
        label, _, bits = lines[i-1].partition(" ")
        if label != str(i) or len(bits) != sum(outputs.values()) or set(bits) - {"0", "1"}:
            raise ValueError(f"{top} event {i}: invalid observation {lines[i-1]!r}")
        for signal, width in outputs.items():
            want = row["expect"][signal]
            actual, bits = int(bits[:width], 2), bits[width:]
            if actual != want and first is None:
                first = (i, signal, want, actual)
    if first != fault:
        raise ValueError(f"{top}: expected first difference {fault}, got {first}")
    result = dict(events=len(rows), trace_sha256=sha256(trace.encode()).hexdigest())
    if first:
        result["first_difference"] = first
    return result


def run_hardware(work, command, top, rows, inputs, outputs, structure, fault=None):
    (work / "stimulus.mem").write_text(stimulus(top, rows, inputs, outputs))
    (work / "tb.sv").write_text(bench(top, len(rows), inputs, outputs))
    report = {}
    for target in TARGETS:
        text = success(invoke(work, command, "--emit", target))
        payload = text.encode()
        stats = report[target] = dict(sha256=sha256(payload).hexdigest(), bytes=len(payload))
        if target in ("sv", "v"):
            write_dut(work, text, target)
            read, raw = yosys_read(target), f"dut.{target}"
        else:
            (work / "dut.il").write_bytes(payload)
            read, raw = "read_rtlil dut.il", "raw.v"
        run(work, "yosys", "-q", "-p",
            f"{read}; hierarchy -check -top {top}; proc; check -assert; "
            "write_json raw.json; write_verilog -noattr raw.v; "
            f"synth -top {top} -noabc; check -assert; "
            "write_json mapped.json; write_verilog -noattr mapped.v")
        for phase, file in (("raw", raw), ("mapped", "mapped.v")):
            modules = json.loads((work / f"{phase}.json").read_text())["modules"]
            cost = structure(top, modules, target if phase == "raw" else None, fault)
            if file == f"{phase}.v":
                check_language(work, "v", phase)
            run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", file, "tb.sv")
            trace = run(work, "vvp", "sim", timeout=120)
            stats[phase] = cost | verify_trace(top, rows, trace, outputs, fault)
    return report
