"""Follow the shared product from four source maps to two HX1K output cones."""
import argparse
import json
from pathlib import Path
from shutil import copyfile

from xumi_tools.coverage import require
from ....stage11.flow import MANIFEST, resolve, tools
from ....stage33b.__main__ import run
from ....syntax.verify_rtl import check_language, yosys_read


TOP = "tap_pair"
SOURCE = Path(__file__).with_name(TOP + ".xum")
FORMATS = ("sv", "v", "rtlil", "gates")
PINS = dict(a=1, b=2, c=3, d=4, y=7, z=8)
TARGETS = {"y": ("left", "c"), "z": ("right", "d")}
BENCH = """module tb;
    reg a, b, c, d;
    wire y, z;
    integer i;
    tap_pair dut(.a(a), .b(b), .c(c), .d(d), .y(y), .z(z));
    initial for (i=0; i<16; i=i+1) begin
        {a,b,c,d}=i;
        #2 $display("%b%b",y,z);
    end
endmodule
"""


def inputs(work, compiler):
    copyfile(SOURCE, work / SOURCE.name)
    cmd = [compiler, SOURCE.name]
    run(work, *cmd, "--emit", "netmap", "-o", "netmap.json")
    verify = ["--verify-map", "netmap.json"]
    for fmt in FORMATS:
        design = "dut." + fmt
        run(work, *cmd, "--emit", fmt, "-o", design)
        if fmt in ("sv", "v"):
            check_language(work, fmt)
        verify.extend(["--verify-" + fmt, design])
    status = json.loads(run(work, *cmd, *verify))
    require(status == dict(ok=True, top=TOP, verified=["map", *sorted(FORMATS)]), status)
    return json.loads((work / "netmap.json").read_bytes())["definitions"][TOP]


def product(module, shared, pending_cleanup):
    """Recover the common subexpression by connectivity in this snapshot only."""
    nodes = module["cells"]
    nets = {k: v["bits"] for k, v in module["netnames"].items()}
    ports = {k: v["bits"] for k, v in module["ports"].items()}
    require(set(ports) == set(PINS) and nets.items() >= ports.items(), "unexpected pins")

    def driver(bits, op):
        name, = [k for k, c in nodes.items() if c["connections"]["Y"] == bits]
        cell = nodes[name]
        require(cell["type"] in ("$" + op, "$_" + op.upper() + "_"), f"wrong {op} at {bits}")
        return name, cell["connections"]

    witnesses = {}
    for port, (tap, data) in TARGETS.items():
        out, xor = driver(ports[port], "xor")
        term, gate = driver(xor["A"], "and")
        require(xor["B"] == ports[data] and gate["A"] == ports["a"] and gate["B"] == ports["b"],
                f"wrong {port} operands")
        if pending_cleanup:
            require(xor["A"] == nets[tap], f"lost {tap}")
        witnesses.update({port: out, tap: term})
    require((witnesses["left"] == witnesses["right"]) == shared, "wrong AND sharing")
    if pending_cleanup:
        dead, gate = driver(nets["unused"], "xor")
        loads = [c["connections"][p] for c in nodes.values() for p in ("A", "B")]
        require(gate["A"] == ports["a"] and gate["B"] == ports["b"] and
                gate["Y"] not in loads + list(ports.values()), "unused still live")
        witnesses["unused"] = dead
    require(set(witnesses.values()) == set(nodes), "unaccounted gate")
    return witnesses


def inspect(work, fmt, definition, before, merged, clean, generic):
    original = product(before, False, True)
    reduced = product(merged, True, True)
    require(reduced["left"] in (original["left"], original["right"]), "different product")
    require(reduced["unused"] == original["unused"] and set(clean["cells"]) ==
            set(merged["cells"]) - {reduced["unused"]}, "unexpected cleanup")
    product(clean, True, False)
    final = product(generic, True, False)
    source = SOURCE.read_text().splitlines()
    output = (work / ("dut." + fmt)).read_text().splitlines()
    sites = {}
    for net, node in original.items():
        signal = definition["signals"][net]
        interval = signal["source"]
        line = source[interval["line"] - 1]
        require(line[interval["column"]-1:interval["end_column"]-1] == net, "declaration")
        drive, = signal["drivers"].values()
        at = drive["source"]
        operator = "&" if net in ("left", "right") else "^"
        require(source[at["line"]-1][at["column"]-1:at["end_column"]-1] == operator and
                drive["references"] == list(TARGETS.get(net, ("a", "b"))), net)
        where = before["cells"][node]["attributes"]["src"]
        if fmt in ("sv", "v"):
            target = drive[fmt]
            expr = output[target["line"]-1][target["column"]-1:target["end_column"]-1]
            require(where.startswith(f"dut.{fmt}:{target['line']}.") and
                    expr == "(" + f" {operator} ".join(drive["references"]) + ")", where)
        else:
            target = definition["netlists"][fmt]["cells"][node]
            require(target["source"] == at and output[target["line"]-1].split() ==
                    ["cell", target["type"], node] and where ==
                    f"{SOURCE.name}:{at['line']}.{at['column']}-{at['line']}.{at['end_column']}", where)
        sites[net] = dict(source=at, output_line=target["line"], node=node)
    return dict(sites=sites, merged=reduced["left"], deleted=reduced["unused"],
                shared_gate=final["left"])


def cones(module, routed):
    """Resolve package pins back to LUT inputs without relying on a cell suffix."""
    pin = {k: p["bits"] for k, p in module["ports"].items()}
    cells = module["cells"]
    if routed:
        for name, pad in pin.items():
            io, = [c["connections"] for c in cells.values() if c["type"] == "SB_IO"
                   and c["connections"]["PACKAGE_PIN"] == pad]
            pin[name] = io["D_OUT_0" if name in TARGETS else "D_IN_0"]
    inputs = {tuple(bits): name for name, bits in pin.items() if name not in TARGETS}
    # ICESTORM_LC uses a pull-down on each unconnected I pin.
    inputs[() if routed else ("0",)] = "0"
    paths = {}
    for out, (_, data) in TARGETS.items():
        name, = [k for k, c in cells.items() if c["connections"].get("O") == pin[out]]
        cell = cells[name]
        require(cell["type"] == ("ICESTORM_LC" if routed else "SB_LUT4"), name)
        ports = [inputs[tuple(cell["connections"][f"I{i}"])] for i in range(4)]
        require(set(ports) == {"a", "b", data, "0"}, f"different support for {out}")
        paths[out] = dict(cell=name, inputs=ports, lut=cell["parameters"]["LUT_INIT"])
        if routed:
            require(cell["parameters"]["DFF_ENABLE"] == "0", "not a combinational LUT")
            paths[out]["site"] = cell["attributes"]["NEXTPNR_BEL"]
    require(paths["y"]["cell"] != paths["z"]["cell"], "unverified LUT replication")
    return paths


def exercise(work, model, mapped, y):
    expected = [f"{(i % 4) ^ (3 if i >= 12 else 0):02b}" for i in range(16)]

    def simulate(name, swap=False):
        bench = BENCH.replace(".y(y), .z(z)", ".y(z), .z(y)") if swap else BENCH
        (work / "bench.v").write_text(bench)
        lib = [] if name in ("decoded", "generic") else [model]
        run(work, "iverilog", "-g2005", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "tb",
            "-o", "sim", name + ".v", *lib, "bench.v")
        return run(work, "vvp", "sim").splitlines()

    # Perturb only entry 0 of the mapped LUT driving y. No change to z.
    params = mapped["modules"][TOP]["cells"][y]["parameters"]
    params["LUT_INIT"] = f"{int(params['LUT_INIT'], 2) ^ 1:016b}"
    (work / "bad.json").write_text(json.dumps(mapped))
    run(work, "yosys", "-qp", "read_json bad.json; write_verilog -noattr bad.v")
    fault = simulate("bad")
    swap = simulate("decoded", swap=True)
    require(fault == ["10", "11", *expected[2:]] and swap == [v[::-1] for v in expected], (fault, swap))
    for view in ("generic", "mapped", "routed", "decoded"):
        require(simulate(view) == expected, view)
    return dict(expected=expected, lut_fault=fault, swapped=swap)


def design(work, fmt, definition, base, model):
    read = yosys_read(fmt) if fmt in ("sv", "v") else f"read_rtlil dut.{fmt}"
    run(work, "yosys", "-qp", f"{read}; hierarchy -check -top tap_pair; "
        "proc -noopt; check -assert; write_json before.json; "
        "opt_merge; check -assert; write_json merged.json; "
        "opt_clean -purge; check -assert; write_json clean.json; design -save common; "
        "synth -flatten -noabc; check -assert; write_json generic.json; write_verilog -noattr generic.v; "
        "design -load common; synth_ice40 -top tap_pair -device hx; check -assert; "
        "write_json mapped.json; write_verilog -noattr mapped.v")
    graphs = [json.loads((work / (stage + ".json")).read_bytes())["modules"][TOP]
              for stage in ("before", "merged", "clean", "generic")]
    report = inspect(work, fmt, definition, *graphs)
    (work / "fixture.pcf").write_text("".join(f"set_io {k} {v}\n" for k, v in PINS.items()))
    run(work, *base, "--seed", "41", "--json", "mapped.json", "--pcf", "fixture.pcf",
        "--asc", "pins.asc", "--write", "routed.json", log="route.log")
    run(work, "yosys", "-qp", "read_json routed.json; rename top tap_pair; write_verilog -noattr routed.v")
    run(work, "icepack", "pins.asc", "pins.bin")
    run(work, "iceunpack", "pins.bin", "decoded.asc")
    run(work, "icepack", "decoded.asc", "copy.bin")
    require((work / "pins.bin").read_bytes() == (work / "copy.bin").read_bytes(), "round trip")
    decoded = run(work, "icebox_vlog", "-D", "-d", "tq144", "-p", "fixture.pcf", "-n", TOP, "decoded.asc")
    (work / "decoded.v").write_text(decoded)
    mapped = json.loads((work / "mapped.json").read_bytes())
    routed = json.loads((work / "routed.json").read_bytes())
    report["mapped"] = cones(mapped["modules"][TOP], False)
    report["routed"] = cones(routed["modules"]["top"], True)
    report["replay"] = exercise(work, model, mapped, report["mapped"]["y"]["cell"])
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--work", type=Path, required=True)
    args = cli.parse_args()
    root = args.work.resolve()
    root.mkdir(parents=True)
    compiler = args.compiler.resolve(strict=True)
    base, model, tools_used = tools(root, resolve(MANIFEST))
    definition = inputs(root, compiler)
    report = dict(tools=tools_used["versions"], compiler=run(root, compiler, "--version").strip())
    for fmt in FORMATS:
        work = root / fmt
        work.mkdir()
        copyfile(root / ("dut." + fmt), work / ("dut." + fmt))
        report[fmt] = design(work, fmt, definition, base, model)
    (root / "results.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
