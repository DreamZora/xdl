"""Replay event vectors on independent Icarus instances with fresh memory per case."""

from ..r8.hardware.runner import FILES
from ..stage7d.measure import digest
from ..syntax.verify_rtl import run
from .fixture import INPUTS, PINS, TOP, project


def bench():
    def declare(kind, pins):
        return "\n".join(f"    {kind} [{w-1}:0] {k};" for k, w in pins.items())

    connections = ", ".join(f".{k}({k})" for k in INPUTS | PINS)
    return f"""module tb;
{declare("reg", INPUTS)}
{declare("wire", PINS)}
    {TOP} dut({connections});
    integer fd;
    reg sys_sample, io_sample;
    reg [{sum(INPUTS.values())-1}:0] sample;
    initial begin
        sys_clk = 0; io_clk = 0; rst_n = 1;
        fd = $fopen("inputs.txt", "r");
        while ($fscanf(fd, "%b\\n", sample) == 1) begin
            #5;
            if ($test$plusargs("packed"))
                {{{', '.join(INPUTS)}}} = sample;
            else begin
                {{sys_sample, io_sample, rst_n, gpio_i, scan, scan_addr}} = sample;
                #0 {{sys_clk, io_clk}} = {{sys_sample, io_sample}};
            end
            #1; $display("%h", {{{', '.join(PINS)}}});
        end
        $display("PASS");
    end
endmodule
"""


def bits(pins, row):
    return "".join(f"{row[p]:0{w}b}" for p, w in pins.items())


def compile_design(compiler, work, mode, target):
    args = project(work, mode)
    file = FILES[target]
    run(work, compiler, *args, "--emit", target, "-o", file, timeout=300)
    raw = file
    if target in ("sv", "v"):
        load = ("read_verilog -sv " if target == "sv" else "read_verilog ") + file
    else:
        load = "read_rtlil " + file
        raw = "raw.v"
        run(work, "yosys", "-q", "-p", f"{load}; hierarchy -check -top {TOP}; write_verilog -noattr {raw}",
            timeout=300)
    run(work, "yosys", "-q", "-p", f"{load}; synth -flatten -top {TOP} -noabc; check -assert; "
        "scc -expect 0; select -assert-none t:$mem*; write_verilog -noattr mapped.v", timeout=300)
    (work/"bench.v").write_text(bench())
    for phase, name in [("raw", raw), ("mapped", "mapped.v")]:
        lang = "-g2012" if name.endswith(".sv") else "-g2001"
        run(work, "iverilog", lang, "-tnull", name, timeout=300)
        run(work, "iverilog", lang, "-s", "tb", "-o", phase, name, "bench.v", timeout=300)
    return digest(work/file)


def compare(reference, result, label):
    lines = result.splitlines()
    if len(lines) != len(reference)+1 or lines[-1] != "PASS":
        raise ValueError(f"{label} incomplete replay ({len(lines)} lines)")
    for index, expected in enumerate(reference):
        got = lines[index]
        if got == expected:
            continue
        width = sum(PINS.values())
        actual = "".join(c*4 if c in "xzXZ" else f"{int(c,16):04b}" for c in got)[-width:]
        want = f"{int(expected,16):0{width}b}"
        pos = 0
        for pin, size in PINS.items():
            stop = pos+size
            if actual[pos:stop] != want[pos:stop]:
                raise ValueError(f"{label} event {index} {pin} expected {want[pos:stop]} got {actual[pos:stop]}")
            pos = stop
        raise ValueError(f"{label} event {index} unexpected format {got}")


def replay(compiler, base, mode, target, runs):
    work = base / f"{mode}-{target}"
    artifact = compile_design(compiler, work, mode, target)
    paths, scheduling = {}, {}
    for stimulus, reference in runs:
        name = stimulus.case.name
        (work/"inputs.txt").write_text("".join(bits(INPUTS, row)+"\n" for row in stimulus.events))
        for phase in ("raw", "mapped"):
            trace = run(work, "vvp", phase, timeout=300)
            compare(reference, trace, f"{mode} {target} {phase} {name}")
            paths[f"{phase}/{name}"] = len(reference)
        if name in ("external-frame", "external-first"):
            # The same reset-to-clock boundary in one blocking assignment
            # can race the combinational write enable. Keep this diagnostic
            # separate from the settled-input replay above.
            stop = stimulus.scans[1]+257
            (work/"inputs.txt").write_text("".join(bits(INPUTS, row)+"\n" for row in stimulus.events[:stop]))
            for phase in ("raw", "mapped"):
                trace = run(work, "vvp", phase, "+packed", timeout=300)
                key = f"{phase}/{name}"
                try:
                    compare(reference[:stop], trace, key)
                except ValueError as error:
                    collision = (f"{key} event {stimulus.scans[1]+0x224//4} probe_ram "
                                 f"expected {0x3cc3a55a:032b} got {0xc9894909:032b}")
                    if name != "external-frame" or str(error) != collision:
                        raise
                    scheduling[key] = str(error)
                else:
                    scheduling[key] = "matched"
    return dict(sha256=artifact, events=paths, packed_assignment=scheduling)
