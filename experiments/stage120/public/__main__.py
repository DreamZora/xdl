"""Replay the public RTL bindings, break their contracts and restore both IPs."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from . import vectors


HERE = Path(__file__).resolve().parent
TOOL = [sys.executable, "-m", "xumi_tools", "rtl_ip"]


def run(*cmd, code=0, cwd=None):
    process = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd, timeout=60)
    if process.returncode != code:
        raise RuntimeError((cmd, process.returncode, process.stdout, process.stderr))
    return process.stdout


def check(actual, expected):
    if actual != expected:
        raise AssertionError((actual, expected))


def cost(work, top, reader, flops):
    script = (f"{reader}; synth -top {top} -flatten -noabc; check -assert; "
              "scc -expect 0; write_json area.json")
    run("yosys", "-qp", script, cwd=work)
    cells = json.loads((work / "area.json").read_text())["modules"][top]["cells"]
    types = [cell["type"] for cell in cells.values() if cell["type"] != "$scopeinfo"]
    check(sum("DFF" in cell for cell in types), flops)
    check(any("LATCH" in cell for cell in types), False)
    return len(types)


def interface(top, width):
    if top == "impulse_filter":
        ins = dict(left=width, center=width, right=width)
        outs = dict(filtered=width, replaced=1)
    else:
        ins = dict(clk=1, rst=1, enable=1, framed=1, body=width, overhead=width)
        outs = dict(total=width + 1)
    return {pin: dict(direction=direction, width=size,
                      signed=top == "impulse_filter" and pin != "replaced")
            for direction, group in (("input", ins), ("output", outs))
            for pin, size in group.items()}


def interface_faults(top, source):
    if top == "impulse_filter":
        yield "signed pin", source.replace("input logic signed", "input logic"), (
            "E_PORT", "signed", "True", "False")
        return

    yield "parameter", source.replace("N", "K"), ("E_PARAM", "N")
    direction = source.replace("enable, framed", "enable, output wire framed")
    yield "direction", direction.replace("    wire [", "    assign framed = enable;\n    wire ["), (
        "E_PORT", "packet_meter.u.framed", "input", "output")
    yield "width", source.replace("[N-2:0] body, overhead",
                                  "[N-1:0] body, input wire [N-2:0] overhead"), (
        "E_PORT", "packet_meter.u.body", "width", "3", "4")


def replay_faults(top, source):
    if top == "impulse_filter":
        yield "unsigned comparison", source.replace(
            "left <= center", "$unsigned(left) <= $unsigned(center)"), (
            34, "after", "filtered", 5, 4, "rtl")
        return

    yield "reset held off", source.replace("if (rst)", "if (rst && enable)"), (
        8, "after", "bytes_seen", 0, 2, "rtl")
    yield "enable ignored", source.replace("else if (enable)", "else"), (
        3, "after", "bytes_seen", 1, 15, "rtl")
    yield "synthesis only", source.replace("        else if (enable)", """
`ifdef SYNTHESIS
        else
`else
        else if (enable)
`endif"""), (3, "after", "bytes_seen", 1, 15, "synth")
    yield "swapped lengths", source.replace("{1'b0, body} + (framed ? {1'b0, overhead}",
                                            "{1'b0, overhead} + (framed ? {1'b0, body}"), (
        2, "after", "bytes_seen", 1, 7, "rtl")
    head, update = source.split("    always")
    internal = head + "    reg [N-1:0] pending;\n    always" + update.replace("total", "pending")
    yield "extra cycle", internal.replace("endmodule", """
    always @(posedge clk) total <= rst ? 0 : pending;
endmodule"""), (2, "after", "bytes_seen", 1, 0, "rtl")
    yield "early reset", internal.replace("endmodule", """
    always @* total = rst ? 0 : pending;
endmodule"""), (8, "before", "bytes_seen", 2, 0, "rtl")


def reject_faults(cmd, top, model, ip, rows, bound):
    if top == "packet_meter":
        # Both implementations share these connections. Only the independent
        # expected results catch the wrong packet lengths at the caller.
        original = model.read_text()
        model.write_text(original.replace("body=payload, overhead=header",
                                          "body=header, overhead=payload"))
        report = json.loads(run(*cmd, code=2))
        diagnostic = json.loads(report["error"])
        check(diagnostic["code"], "E_MISMATCH")
        event = diagnostic["event"]
        check((event["index"], event["phase"], event["signal"], event["expected"], event["actual"]),
              (2, "after", "bytes_seen", 1, 7))
        print(top, "swapped Xumi connections", event)
        check(bound.exists(), False)
        model.write_text(original)

    source = ip.read_text()
    for label, text, expected in interface_faults(top, source):
        ip.write_text(text)
        report = json.loads(run(*cmd, code=2))
        check(report["status"], "error")
        for part in expected:
            if part not in report["error"]:
                raise AssertionError((label, part, report))
        print(top, label, report["error"].split(":")[0])
        check(bound.exists(), False)

    keys = ("sample", "phase", "signal", "expected", "actual", "view")
    for label, text, expected in replay_faults(top, source):
        ip.write_text(text)
        report = json.loads(run(*cmd, code=1))
        check(report["status"], "mismatch")
        first = report["first"]
        check(tuple(first[k] for k in keys), expected)
        check(first["inputs"], rows[first["sample"] - 1]["inputs"])
        print(top, label, first)
        check(bound.exists(), False)
    ip.write_text(source)


def exercise(work, compiler, top, width):
    meter = top == "packet_meter"
    ip = work / ("legacy_bytes.v" if meter else "legacy_median.sv")
    ip.write_text((HERE / ip.name).read_text())
    key, value = ("N", width + 1) if meter else ("W", width)
    params = {key: value}
    rtl = ["--rtl", ip, "--module", ip.stem]
    inspected = json.loads(run(*TOOL, *rtl, "-P", f"{key}={value}"))
    check(inspected["status"], "inspected")
    check(inspected["parameters"], params)
    check(inspected["ports"], interface(top, width))

    rows = list(vectors.packet_meter(width) if meter else vectors.impulse_filter(width))
    stimulus = work / "vectors.jsonl"
    stimulus.write_text(vectors.jsonl(rows))
    model = work / f"{top}.xum"
    model.write_text((HERE / model.name).read_text())
    design = [model, "-P", f"W={width}"]
    if meter:
        design += ["--lib", HERE / "byte_counter.xum"]
    bound = work / "bound.v"
    cmd = [*TOOL, *design, "--compiler", compiler, *rtl, "--sim", stimulus, "--out", bound]
    if meter:
        cmd += ["--instance", "packet_meter.u"]

    if width == 3:
        reject_faults(cmd, top, model, ip, rows, bound)
    result = json.loads(run(*cmd))
    check(result["status"], "sampled")
    check(result["samples"], len(rows))
    check(result["parameters"], params)
    check(result["instance"], "packet_meter.u" if meter else top)
    check(result["ports"], inspected["ports"])
    check(result["module"], ip.stem)
    check(result["top"], top)

    # Inspect the actual deliverable with the original IP, not a substitute top.
    run("iverilog", "-g2001" if meter else "-g2012", "-tnull", "-s", top, bound, ip)
    run(compiler, *design, "--emit", "v", "-o", work / "model.v")
    flops = width + 1 if meter else 0
    plain = cost(work, top, "read_verilog model.v", flops)
    reader = "read_verilog" if meter else "read_verilog -sv"
    external = cost(work, top, f"{reader} bound.v {ip.name}; select -assert-count 1 t:{ip.stem}", flops)
    print(top, f"W={width}", len(rows), "samples; model/IP cells", plain, external, "DFF", flops)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    args = parser.parse_args()
    for top in ("impulse_filter", "packet_meter"):
        for width in (1, 3, 9, 65):
            with TemporaryDirectory() as tmp:
                exercise(Path(tmp), args.compiler, top, width)


if __name__ == "__main__":
    main()
