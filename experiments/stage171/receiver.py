"""Independent downstream caller: accepts RTL/IL and a stimulus set, no producer inputs."""
import re

from experiments.stage78lang.replay import require
from experiments.stage92.mask.clients import pack, testbench
from experiments.stage170.downstream import run, synthesize


def overrides(parameters):
    def literal(n):
        if isinstance(n, bool):
            return f"1'b{int(n)}"
        return str(n) if n < 0 else f"{max(1, n.bit_length())}'d{n}"

    return ", ".join(f".{name}({literal(value)})" for name, value in parameters.items())


def instance(case, prefix="", fault=None):
    params = case.params.copy()
    if fault == "tag":
        params["TAG_MSB"] = not params["TAG_MSB"]
    pins = {key: prefix + key if key != "clk" else key for key in (*case.inputs, *case.outputs)}
    if fault == "flush":
        pins["flush"] = "flush & en"
    bindings = ", ".join(f".{pin}({signal})" for pin, signal in pins.items())
    return f"  {case.top} #({overrides(params)}) {prefix}dut({bindings});"


def wrapper(case, legs=None, fault=None):
    ports = [f"  {kind} wire [{n-1}:0] {pin}"
             for kind, group in (("input", case.inputs), ("output", case.outputs))
             for pin, n in group.items()]
    body = (instance(case, fault=fault) if legs is None else
            "\n".join(instance(leg, prefix) for prefix, leg in zip(("a_", "b_"), legs, strict=True)))
    return "module Receiver(\n" + ",\n".join(ports) + "\n);\n" + body + "\nendmodule\n"


def observe(work, source, case, top, fault=None):
    dialect = "-g2012" if source.endswith(".sv") else "-g2005"
    run(work, "iverilog", dialect, "-s", top, "-tnull", *source.split())
    run(work, "iverilog", dialect, "-s", "bench", "-o", "trace", *source.split(), "bench.v")
    log = run(work, "vvp", "trace")
    expected_notice = case.notice and top == "Receiver" and source.endswith(".sv")
    require(log.count("NOTICE N_UNVERIFIED_PARAMS") == int(expected_notice),
            (case.name, source, log[:120]))
    actual = [line[6:] for line in log.splitlines() if line.startswith("TRACE ")]
    expected = [" ".join(pack(row[k], case.outputs)) for row in case.rows
                for k in ("before", "expect") if k in row]
    require(len(actual) == len(expected), (case.name, source, len(actual), log[:250]))
    for i, (got, want) in enumerate(zip(actual, expected, strict=True)):
        if got != want:
            edge = (i + 1) // 2 + 1
            phase = "before" if i % 2 else "after"
            require(fault == edge and phase == "after" and set(got) <= {"0", "1"},
                    (case.name, source, edge, phase, want, got, fault))
            return dict(edge=edge, phase=phase, expected=int(want, 2), actual=int(got, 2))
    require(fault is None, (source, "missed fault", fault))


def verify(work, case, rtl, fmt="sv", *, symbolic=False, legs=None):
    """One side-by-side comparison to the independent edge log, before and after synthesis."""
    top = "Receiver" if symbolic else case.top
    work.mkdir()
    source = "design." + fmt
    (work / source).write_text(rtl)
    if symbolic:
        source += " receiver.sv"
    (work / "rows.txt").write_text("".join("".join(pack(r["inputs"], case.inputs)) + "\n"
                                          for r in case.rows))
    bench = testbench(case.inputs, case.outputs, top, case.rows)
    (work / "bench.v").write_text(bench.replace('$display("', '$display("TRACE '))
    faults = {}
    if symbolic and case.name == "mix":
        for error, edge in [("tag", 4), ("flush", 5)]:
            (work / "receiver.sv").write_text(wrapper(case, fault=error))
            faults[error] = observe(work, source, case, top, edge)
    if symbolic:
        (work / "receiver.sv").write_text(wrapper(case, legs))
    counts = synthesize(work, source, fmt, top, case.inputs, case.outputs)
    require(counts["flops"] == case.flops, (case.name, fmt, case.flops, counts))
    observe(work, source if fmt in ("v", "sv") else "before.v", case, top)
    observe(work, "mapped.v", case, top)
    return counts | ({"faults": faults} if faults else {})


def reject(work, rtl, top, arguments):
    """Use whole-width actuals and a portless consumer so pin diagnostics cannot reject them."""
    work.mkdir()
    inst = f"module Bad; {top} #({overrides(arguments)}) dut(); endmodule\n"
    (work / "design.sv").write_text(rtl)
    (work / "bad.sv").write_text(inst)
    iv = run(work, "iverilog", "-g2012", "-s", "Bad", "-tnull", "design.sv", "bad.sv", fail=True)
    ys = run(work, "yosys", "-qp",
             "read_verilog -sv design.sv bad.sv; hierarchy -check -top Bad", fail=True)

    if "FRAME" in arguments:
        require("Cannot override localparam `FRAME`" in iv and
                "does not have a parameter named 'FRAME'" in ys, (iv, ys))
        return "Cannot override localparam FRAME", "No parameter named FRAME"

    def diagnostic(log):
        code = re.search(r"XUMI_INVALID_\w+_L\d+_C\d+", log)
        require(code and code[0] in rtl, (top, arguments, log))
        if top == "framed":
            require(code[0].startswith("XUMI_INVALID_WHERE_L5_"), (arguments, log))
        return code[0]

    return diagnostic(iv), diagnostic(ys)
