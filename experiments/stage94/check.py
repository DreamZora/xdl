"""Shared self-checking pin bench, independent language parsing and gate replay."""
import argparse
from collections import Counter
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from .spec import IDS, ports, cases


def run(work, *cmd, timeout=90):
    result = subprocess.run(cmd, cwd=work, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"{cmd[0]} returned {result.returncode}: {result.stdout[-1600:]}")
    return result.stdout


def bench(work, key, *, alter=None):
    ins, outs = ports(key)
    controls = [k for k in ins if k not in ("clk", "clk_src", "clk_dst")]
    rows = []
    clocks = [k for k in ins if k not in controls]
    width = sum(ins[k] for k in controls) + len(clocks) + 1 + 2 * sum(outs.values())
    for index, (values, before, after) in enumerate(cases(key)):
        if alter:
            values = alter(key, index, values, before, after)
        fields = [(ins[k], values[k]) for k in controls]
        fields.extend((1, values.get(clock, 1)) for clock in clocks)
        fields.append((1, int(before is not None)))
        for observed in (before, after):
            fields.extend((bits, observed[k] if observed else 0) for k, bits in outs.items())
        packed = ''.join(f"{x:0{w}b}" for w, x in fields)
        if len(packed) != width:
            raise ValueError(f"{key}:{index}: value exceeds declared width")
        rows.append(f"{int(packed, 2):0{(width+3)//4}x}\n")
    (work / "stim.hex").write_text("".join(rows))
    drive = controls + ["pulse_" + k for k in clocks] + ["sample_before"]
    tb = ["module testbench;", "integer i;", f"reg [{width-1}:0] steps [0:{len(rows)-1}];",
          "reg sample_before;"]
    for key_in, bits in ins.items():
        tb.append(f"reg [{bits-1}:0] {key_in};")
    for clock in clocks:
        tb.append(f"reg pulse_{clock};")
    for port, bits in outs.items():
        tb.append(f"wire [{bits-1}:0] {port};")
    for phase in ("pre", "post"):
        for port, bits in outs.items():
            drive.append(f"{phase}_{port}")
            tb.append(f"reg [{bits-1}:0] {phase}_{port};")
    tb.append("Trial uut(" + ", ".join(f".{k}({k})" for k in (*ins, *outs)) + ");")
    tb.extend(["initial begin", '$readmemh("stim.hex", steps);'])
    # Apply a real assertion edge even if both clocks are stopped at reset.
    if key == "cdc":
        tb.append("rst_n = 1;")
    tb.extend(f"{clock} = 0;" for clock in clocks)
    tb.extend(["#1;", f"for (i=0; i<{len(rows)}; i=i+1) begin",
               "{" + ", ".join(drive) + "} = steps[i];", "#2;"])
    for phase in ("pre", "post"):
        cond = "sample_before && " if phase == "pre" else ""
        for port in outs:
            tb.append(f'if ({cond}{port} !== {phase}_{port}) '
                      f'$fatal(1, "{key} step=%0d {phase}.{port} expected=%h actual=%h", '
                      f'i, {phase}_{port}, {port});')
        if phase == "pre" and clocks:
            tb.append("{" + ", ".join(clocks) + "} <= {" +
                      ", ".join("pulse_" + k for k in clocks) + "};")
            tb.append("#2;")
    tb.extend(f"{clock} = 0;" for clock in clocks)
    tb.extend(["#1;", "end", f'$display("PASS {key} {len(rows)}");', "$finish;", "end", "endmodule"])
    (work / "tb.sv").write_text("\n".join(tb) + "\n")
    return len(rows)


def simulate(work, rtl, key, count):
    run(work, "iverilog", "-g2012", "-s", "testbench", "-o", "sim", rtl, "tb.sv")
    output = run(work, "vvp", "sim")
    if f"PASS {key} {count}" not in output:
        raise RuntimeError(f"{key}: simulation ended before all samples: {output[-500:]}")


def leaves(modules, name):
    # A kept hierarchy (e.g. Spinal BufferCC) still contributes every instance.
    counts = Counter()
    for cell in modules[name]["cells"].values():
        kind = cell["type"]
        if kind in modules and "blackbox" not in modules[kind]["attributes"]:
            counts.update(leaves(modules, kind))
        else:
            counts[kind] += 1
    return counts


def check(work, source, key, *, synth=False):
    raw = "dut" + source.suffix
    shutil.copyfile(source, work / raw)
    count = bench(work, key)
    if source.suffix == ".il":
        load = f"read_rtlil {raw}"
        raw = "translated.v"
        run(work, "yosys", "-q", "-p", f"{load}; hierarchy -check -top Trial; write_verilog -noattr {raw}")
    else:
        load = ("read_verilog -sv " if source.suffix == ".sv" else "read_verilog ") + raw
    mode = "-g2012" if raw.endswith(".sv") else "-g2005"
    run(work, "iverilog", mode, "-s", "Trial", "-tnull", raw)
    simulate(work, raw, key, count)
    result = {"steps": count}
    if synth:
        run(work, "yosys", "-q", "-p",
            f"{load}; hierarchy -check -top Trial; synth -top Trial -flatten -noabc; "
            "check -assert; scc -expect 0; select -assert-none t:$_DLATCH*; "
            "write_verilog -noattr net.v; write_json net.json")
        simulate(work, "net.v", key, count)
        modules = json.loads((work / "net.json").read_text())["modules"]
        net = modules["Trial"]
        actual = {name: (desc["direction"], len(desc["bits"])) for name, desc in net["ports"].items()}
        expected = {name: (direction, width) for direction, group in zip(("input", "output"), ports(key))
                    for name, width in group.items()}
        if actual != expected:
            raise ValueError(f"{key} changed ports: {actual.items() ^ expected.items()}")
        cells = leaves(modules, "Trial")
        cells.pop("$scopeinfo", None)
        result.update(net_steps=count, cells=cells.total(),
                      flops=sum(n for name, n in cells.items() if "DFF" in name))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("keys", nargs="*")
    parser.add_argument("--synth", action="store_true")
    parser.add_argument("--suffix", choices=(".sv", ".v", ".il", ".gates.il"), default=".sv")
    args = parser.parse_args()
    for key in args.keys or IDS:
        with TemporaryDirectory() as tmp:
            result = check(Path(tmp), args.out / (key + args.suffix), key, synth=args.synth)
            print(key, result, flush=True)


if __name__ == "__main__":
    main()
