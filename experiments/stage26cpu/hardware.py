"""Replay the original flat interpreter observations on the new library-based artifacts."""
import json
from pathlib import Path
import shutil

from ..r8.hardware.runner import FILES
from ..stage7a.runner import check_ports
from ..stage7d.measure import digest
from ..stage8b.hardware.audit import mapped
from ..syntax.verify_rtl import run
from .project import EVENT, PINS, TOP
from .stimulus import pack
from .verify import unqualify


def bench():
    def declare(kind, pins):
        return "\n".join(f"    {kind} [{n-1}:0] {k};" for k, n in pins.items())

    connections = ", ".join(f".{k}({k})" for k in EVENT | PINS)
    return f"""module tb;
{declare('reg', EVENT)}
{declare('wire', PINS)}
    {TOP} dut({connections});
    integer fd;
    reg sys_sample, io_sample;
    reg [{sum(EVENT.values())-1}:0] sample;
    initial begin
        sys_clk = 0; io_clk = 0; rst_n = 1;
        fd = $fopen("inputs.txt", "r");
        while ($fscanf(fd, "%b\\n", sample) == 1) begin
            #5 {{sys_sample, io_sample, rst_n, gpio_i, scan, scan_addr}} = sample;
            #0 {{sys_clk, io_clk}} = {{sys_sample, io_sample}};
            #1 $display("%b", {{{', '.join(PINS)}}});
        end
        $display("PASS");
    end
endmodule
"""


def compare(label, reference, text):
    got = text.splitlines()
    if len(got) != len(reference)+1 or got[-1] != "PASS":
        raise ValueError(f"{label} incomplete replay")
    for i, want in enumerate(reference):
        if want == got[i]:
            continue
        at = 0
        for key, width in PINS.items():
            stop = at+width
            if want[at:stop] != got[i][at:stop]:
                raise ValueError(f"{label} event {i} {key} expected {want[at:stop]} got {got[i][at:stop]}")
            at = stop
        raise ValueError(f"{label} event {i} width")


def synth(work, file, target, replay):
    load = {"sv": "read_verilog -sv", "v": "read_verilog"}.get(target, "read_rtlil")
    direct = target not in ("sv", "v")
    start = f"{load} {file}; hierarchy -check -top {TOP};"
    # The Verilog writer changes the cell count of a later synth in Yosys 0.52.
    # Use a separate process so both layouts enter synthesis in the same state.
    if direct and replay:
        run(work, "yosys", "-q", "-p", start + " write_verilog -noattr raw.v", timeout=600)
    save = "write_verilog -noattr mapped.v;" if replay else ""
    script = (f"{start} "
              f"synth -flatten -top {TOP} -noabc; check -assert; scc -expect 0; "
              f"select -assert-none t:$mem*; write_json cells.json; {save}")
    run(work, "yosys", "-q", "-p", script, timeout=600)
    modules = json.loads((work/"cells.json").read_bytes())["modules"]
    if set(modules) != {TOP}:
        raise ValueError("incomplete flatten")
    top = modules[TOP]
    check_ports(top, EVENT, PINS)
    cells = {k: v for k, v in top["cells"].items() if v["type"] != "$scopeinfo"}
    return mapped(dict(cells=cells))


def replay(folder, target, old_file, new_file, runs):
    """Both exports are already bound to the checked netmaps."""
    work = folder / target
    work.mkdir(parents=True)
    file = FILES[target]
    old = "old"+Path(file).suffix
    shutil.copyfile(old_file, work/old)
    shutil.copyfile(new_file, work/file)
    results = dict(old=synth(work, old, target, False), new=synth(work, file, target, True))
    if results["old"]["flops"] != results["new"]["flops"]:
        raise ValueError(f"{target} sequential state changed")
    if results["old"] != results["new"]:
        # Counterfactual: keep the new source spans and only remove module prefixes.
        control = "short"+Path(file).suffix
        (work/control).write_text(unqualify((work/file).read_text()))
        results["short"] = synth(work, control, target, False)
    print(target, results, flush=True)
    (work/"bench.v").write_text(bench())
    raw = file if target in ("sv", "v") else "raw.v"
    for phase, rtl in (("raw", raw), ("mapped", "mapped.v")):
        language = "-g2012" if rtl.endswith(".sv") else "-g2001"
        run(work, "iverilog", language, "-tnull", rtl, timeout=600)
        run(work, "iverilog", language, "-s", "tb", "-o", phase, rtl, "bench.v", timeout=600)
        results[phase] = {}
        for stimulus, expected in runs:
            name = stimulus.case.name
            (work/"inputs.txt").write_text("\n".join(pack(EVENT, stimulus.events))+"\n")
            text = run(work, "vvp", phase, timeout=300)
            compare(f"{target} {phase} {name}", expected, text)
            results[phase][name] = len(expected)
        print(target, phase, "passed", flush=True)
    if digest(work/file) != digest(new_file) or digest(work/old) != digest(old_file):
        raise ValueError("export changed during replay")
    return results
