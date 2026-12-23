"""Run shared vectors on emitted RTL and count generic cells for default parameters."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from . import cases_blink, cases_comb, cases_flow, cases_fsm, cases_seq
from .frontend import compile_source
from .verify_rtl import ROOT, run


def packed(ports, values):
    if values.keys() != ports.keys():
        raise ValueError(f"port mismatch: expected {list(ports)}, got {list(values)}")
    bits = []
    for name, width in ports.items():
        value = values[name]
        if not isinstance(value, int) or not 0 <= value < (1 << width):
            raise ValueError(f"{name}={value} does not fit {width} bits")
        bits.append(f"{value:0{width}b}")
    return "".join(bits)


def simulate(work, design, vectors):
    inputs = design.inputs.copy()
    outputs = design.outputs
    if design.latch or len(design.domains) > 1:
        raise ValueError("use an event-level testbench for latches or multiple domains")
    domain = next(iter(design.domains.values()), None)
    if domain and (domain.edge == "both" or domain.async_sync or not domain.reset):
        raise ValueError("use an event-level testbench for this domain")
    clock = domain.clock if domain else None
    if domain:
        inputs.pop(clock)
        idle = int(domain.edge == "falling")
    if not vectors or (domain and vectors[0][0].get(domain.reset) != int(domain.active_high)):
        raise ValueError("expected nonempty vectors starting with reset for clocked designs")

    # Keep the testbench small for exhaustive truth tables.
    # (stimulus, post-edge outputs[, pre-edge outputs]). Pre-edge data is the
    # actual payload transferred on a handshake, not the following queue head.
    before = len(vectors[0]) == 3
    rows = []
    for sample in vectors:
        if len(sample) != 2 + before:
            raise ValueError("inconsistent sample format")
        rows.append(packed(inputs, sample[0]) + "".join(packed(outputs, v) for v in sample[1:]))
    (work / "vectors.bin").write_text("\n".join(rows) + "\n")
    lines = ["module tb;", "integer i;"]
    groups = [("logic", design.inputs, ""), ("wire", outputs, ""), ("logic", outputs, "expected_")]
    if before:
        groups.append(("logic", outputs, "before_"))
    for kind, ports, prefix in groups:
        for name, width in ports.items():
            lines.append(f"{kind} [{width-1}:0] {prefix}{name};")
    bindings = ", ".join(f".{name}({name})" for name in design.inputs | outputs)
    signals = ", ".join(prefix + name for _, ports, prefix in groups
                        if prefix for name in ports)
    stimulus = ", ".join(inputs)
    lines.extend([
        f"{design.name} dut({bindings});",
        f"logic [{len(rows[0])-1}:0] samples [0:{len(rows)-1}];",
        "initial begin",
        '$readmemb("vectors.bin", samples);',
        f"{clock} = {idle};" if clock else "",
        f"for (i = 0; i < {len(rows)}; i = i + 1) begin",
        f"{{{stimulus}, {signals}}} = samples[i]; #1;",
    ])

    def compare(prefix):
        for name in outputs:
            lines.append(
                f'if ({name} !== {prefix}{name}) $fatal(1, '
                f'"sample %0d: {name}=%b {prefix}{name}=%b inputs=%b", '
                f'i+1, {name}, {prefix}{name}, {{{stimulus}}});'
            )

    if before:
        lines.append("if (i > 0) begin")  # No defined state until the first reset.
        compare("before_")
        lines.append("end")
    if clock:
        lines.append(f"{clock} = {1 - idle}; #1;")
    compare("expected_")
    lines.extend([f"{clock} = {idle}; #1;" if clock else "", "end", '$display("PASS");',
                  "$finish;", "end", "endmodule"])
    (work / "tb.sv").write_text("\n".join(lines) + "\n")
    run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", "dut.sv", "tb.sv")
    if "PASS" not in run(work, "vvp", "sim").splitlines():
        raise RuntimeError("testbench stopped before checking all vectors")


def synthesize(work, name):
    run(work, "yosys", "-q", "-p", f"read_verilog -sv dut.sv; synth -top {name} "
        "-noabc; check -assert; write_json netlist.json")
    netlist = json.loads((work / "netlist.json").read_text())
    cells = netlist["modules"][name]["cells"].values()
    return len(cells), sum("DFF" in cell["type"] for cell in cells)


def verify(variant):
    results = {}
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for group in (cases_comb, cases_blink, cases_seq, cases_fsm, cases_flow):
            for circuit, params, vectors in group.cases():
                source = ROOT / "examples" / circuit / f"{variant}.xdl"
                row = results.setdefault(
                    circuit, dict(variant=variant, circuit=circuit, configs=0, vectors=0)
                )
                try:
                    design = compile_source(source.read_text(), params)
                    if design.variant != variant:
                        raise ValueError(f"expected {variant}, got {design.variant}")
                    (work / "dut.sv").write_text(design.rtl())
                    simulate(work, design, vectors)
                    if not params:
                        row["cells"], row["dffs"] = synthesize(work, design.name)
                except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
                    raise SystemExit(f"{source.relative_to(ROOT)} {params}: {exc}") from exc
                row["configs"] += 1
                row["vectors"] += len(vectors)
    for circuit, row in results.items():
        if "cells" not in row:
            raise SystemExit(f"{circuit} lacks a default configuration")
    return list(results.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variants", nargs="+", choices=["next", "clocked", "step"])
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    missing = [tool for tool in ("iverilog", "vvp", "yosys") if not shutil.which(tool)]
    if missing:
        parser.error("missing from PATH: " + ", ".join(missing))
    rows = [row for variant in args.variants for row in verify(variant)]
    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        print("variant  circuit        configs vectors cells DFFs")
        for row in rows:
            print("{variant:8} {circuit:14} {configs:7d} {vectors:7d} "
                  "{cells:5d} {dffs:4d}".format(**row))


if __name__ == "__main__":
    main()
