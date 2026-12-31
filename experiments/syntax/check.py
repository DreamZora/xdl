"""Run shared vectors on emitted RTL and count generic cells for default parameters."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from .frontend import compile_source
from .ir import width as bit_width
from .names import sv_id
from .suite import corpus, VARIANTS, cases
from .verify_rtl import run, target_option, write_dut, yosys_read


# Even a child module may be called tb. Xumi source names cannot contain '$'.
BENCH_TOP = "xumi$tb"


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


def run_tb(work, target="sv", *, top="tb", simulation_timeout=30):
    # The independent testbench may use SystemVerilog with either DUT language.
    run(work, "iverilog", "-g2012", "-s", top, "-o", "sim", f"dut.{target}", "tb.sv")
    trace = run(work, "vvp", "sim", timeout=simulation_timeout)
    if "PASS" not in trace.splitlines():
        raise RuntimeError(f"testbench stopped before checking all vectors\n{trace}")


def simulate(work, design, vectors, target="sv", *, simulation_timeout=30):
    inputs = {n: bit_width(kind) for n, kind in design.inputs.items()}
    outputs = {n: bit_width(kind) for n, kind in design.outputs.items()}
    ports = inputs.copy()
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
    lines = [f"module {BENCH_TOP};", "integer i;"]
    # Bind escaped public identifiers to a private signal family for each role.
    groups = [("logic", ports, "port"), ("wire", outputs, "port"), ("logic", outputs, "expected")]
    if before:
        groups.append(("logic", outputs, "before"))
    for kind, fields, role in groups:
        for name, width in fields.items():
            lines.append(f"{kind} [{width-1}:0] {role}${name};")
    bindings = ", ".join(f".{sv_id(name)}(port${name})" for name in ports | outputs)
    stimulus = [f"port${name}" for name in inputs]
    signals = [f"{role}${name}" for _, fields, role in groups if role != "port" for name in fields]
    columns = ", ".join(stimulus + signals)
    lines.extend([
        f"{sv_id(design.name)} dut({bindings});",
        f"logic [{len(rows[0])-1}:0] samples [0:{len(rows)-1}];",
        "initial begin",
        '$readmemb("vectors.bin", samples);',
        f"port${clock} = {idle};" if clock else "",
        f"for (i = 0; i < {len(rows)}; i = i + 1) begin",
        f"{{{columns}}} = samples[i]; #1;",
    ])

    def compare(role):
        fmt = "%b" if stimulus else "-"
        args = ", {" + ", ".join(stimulus) + "}" if stimulus else ""
        for name in outputs:
            lines.append(
                f'if (port${name} !== {role}${name}) $fatal(1, '
                f'"sample %0d: {name}=%b {role}_{name}=%b inputs={fmt}", '
                f'i+1, port${name}, {role}${name}{args});'
            )

    if before:
        lines.append("if (i > 0) begin")  # No defined state until the first reset.
        compare("before")
        lines.append("end")
    if clock:
        lines.append(f"port${clock} = {1 - idle}; #1;")
    compare("expected")
    lines.extend([f"port${clock} = {idle}; #1;" if clock else "", "end", '$display("PASS");',
                  "$finish;", "end", "endmodule"])
    (work / "tb.sv").write_text("\n".join(lines) + "\n")
    run_tb(work, target, top=BENCH_TOP, simulation_timeout=simulation_timeout)


def synthesize(work, name, target="sv"):
    run(work, "yosys", "-q", "-p", f"{yosys_read(target)}; synth -top {name} "
        "-noabc; check -assert; write_json netlist.json")
    netlist = json.loads((work / "netlist.json").read_text())
    cells = netlist["modules"][name]["cells"].values()
    return len(cells), sum("DFF" in cell["type"] for cell in cells)


def verify(variant, target="sv"):
    results = {}
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for circuit, params, vectors in cases((variant,)):
            source = corpus() / circuit / f"{variant}.xum"
            row = results.setdefault(
                circuit, dict(variant=variant, circuit=circuit, configs=0, vectors=0)
            )
            try:
                design = compile_source(source.read_text(), params)
                if design.variant != variant:
                    raise ValueError(f"expected {variant}, got {design.variant}")
                write_dut(work, design.rtl(target=target), target)
                simulate(work, design, vectors, target)
                if not params:
                    row["cells"], row["dffs"] = synthesize(work, design.name, target)
            except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
                raise SystemExit(f"{source.relative_to(corpus().parent)} {params}: {exc}") from exc
            row["configs"] += 1
            row["vectors"] += len(vectors)
    return list(results.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variants", nargs="+", choices=VARIANTS)
    parser.add_argument("--json", action="store_true")
    target_option(parser)
    args = parser.parse_args()
    missing = [tool for tool in ("iverilog", "vvp", "yosys") if not shutil.which(tool)]
    if missing:
        parser.error("missing from PATH: " + ", ".join(missing))
    rows = [row for variant in args.variants for row in verify(variant, args.target)]
    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        print("variant  circuit        configs vectors cells DFFs")
        for row in rows:
            print("{variant:8} {circuit:14} {configs:7d} {vectors:7d} "
                  "{cells:5d} {dffs:4d}".format(**row))


if __name__ == "__main__":
    main()
