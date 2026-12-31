"""Compare to the committed evidence or collect a new report with --write NEW_FILE."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

from experiments.evidence_output import new_report, save_report
from . import KINDS, reference, workload, witness
from ...legacy_patch import release_tree
from ...example_history import ROOT as HISTORY

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
REPORT = HERE / "results.json"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(cwd, *args):
    job = subprocess.run(args, cwd=cwd, capture_output=True, text=True)
    if job.returncode:
        raise RuntimeError(f"{args} failed: {job.stderr} {job.stdout[-400:]}")
    return job.stdout


def signature(cwd, compiler, source, width):
    doc = json.loads(run(cwd, compiler, source, "-P", f"W={width}", "--emit", "signature"))
    for group in ("inputs", "outputs", "domains"):
        for pin in doc[group].values():
            del pin["at"]
    return {k: doc[k] for k in ("inputs", "outputs", "domains")}


def bench(width, rows):
    def check(pins):
        constant = f"{{1'd{pins['ready_in']},1'd{pins['valid_out']},{width}'d{pins['data_out']}}}"
        return f"if ({{ready_in,valid_out,data_out}} !== {constant}) begin $display(\"FAIL %t\",$time); $finish; end"

    lines = [f"""module tb;
reg clk, rst, valid_in, ready_out;
reg [{width-1}:0] data_in;
wire ready_in, valid_out;
wire [{width-1}:0] data_out;
Slot dut(.clk(clk), .rst(rst), .valid_in(valid_in), .data_in(data_in),
         .ready_out(ready_out), .ready_in(ready_in), .valid_out(valid_out), .data_out(data_out));
initial begin clk=0;"""]
    for row in rows:
        lines.append(" ".join(f"{key}={n};" for key, n in row["inputs"].items()) + " #2;")
        if "before" in row:
            lines.append(check(row["before"]))
        lines.extend(("clk=1; #2;", check(row["expect"]), "clk=0; #2;"))
    return "\n".join(lines + ['$display("PASS"); $finish; end endmodule'])


def structure(top):
    """Follow combinational cell inputs to outputs. Break paths at flops."""
    gates, flops = [], 0
    for cell in top["cells"].values():
        if cell["type"] == "$scopeinfo" and not cell["connections"]:
            continue
        if "DFF" in cell["type"]:
            flops += len(cell["connections"]["Q"])
            continue
        if cell["type"] not in {"$_AND_", "$_OR_", "$_NOT_", "$_XOR_", "$_MUX_"}:
            raise ValueError(cell["type"])
        ins, outs = set(), set()
        for p, bits in cell["connections"].items():
            (ins if cell["port_directions"][p] == "input" else outs).update(bits)
        gates.append((ins, outs))

    def path(start, end):
        bits = set(top["ports"][start]["bits"])
        length = -1
        while length != len(bits):
            length = len(bits)
            for src, dst in gates:
                if src & bits:
                    bits.update(dst)
        return bool(bits.intersection(top["ports"][end]["bits"]))

    return dict(ff_bits=flops, ready=path("ready_out", "ready_in"),
                valid=path("valid_in", "valid_out"), data=path("data_in", "data_out"))


def hardware(cwd, command, width, rows):
    (cwd / "tb.v").write_text(bench(width, rows))
    shapes = {}
    for fmt, reader in (("sv", "read_verilog -sv"), ("v", "read_verilog"),
                        ("rtlil", "read_rtlil"), ("gates", "read_rtlil")):
        run(cwd, *command, "--emit", fmt, "-o", "design")
        run(cwd, "yosys", "-qp", f"{reader} design; synth -top Slot -flatten -noabc; "
            "check -assert; write_verilog -noattr net.v; write_json net.json")
        run(cwd, "iverilog", "-g2005", "-s", "tb", "-o", "sim", "net.v", "tb.v")
        out = run(cwd, "vvp", "sim").strip()
        if out.splitlines()[:1] != ["PASS"]:
            raise ValueError(f"{fmt}: reconstructed waveforms differ {out}")
        shapes[fmt] = structure(json.loads((cwd / "net.json").read_text())["modules"]["Slot"])
    if any(v != shapes["sv"] for v in shapes.values()):
        raise ValueError(shapes)
    return shapes["sv"]


def simulate(cwd, command, name, width):
    rows = reference(name, workload(width, name))
    trace = "".join(json.dumps(row) + "\n" for row in rows)
    (cwd / "stim").write_text(trace)
    output = run(cwd, *command, "--sim", "stim").splitlines()
    expected = [dict(after=row["expect"], before=row.get("before"), sample=i)
                for i, row in enumerate(rows, 1)]
    expected.append(dict(checked=len(rows), engine="interpreter", samples=len(rows), status="ok"))
    if [json.loads(line) for line in output] != expected:
        raise ValueError((name, width, "trace or sample count differs"))
    result = dict(edges=len(rows), stimulus=sha(cwd / "stim"),
                  synthesized=hardware(cwd, command, width, rows))
    if width == 8:
        result.update(witness(rows))
        if name == "XStored":
            (cwd / "baseline").write_text(trace)
        else:
            reject = subprocess.run([*command, "--sim", "baseline"], cwd=cwd,
                                    text=True, capture_output=True)
            first = re.search(r"E_MISMATCH: sample \d+ phase=\w+ signal=\w+ expected=\d+ actual=\d+",
                              reject.stderr)
            if reject.returncode == 0 or not first:
                raise ValueError(reject.stderr)
            result["against_stored"] = first.group()
    return result


def audit(compiler, stable):
    with tempfile.TemporaryDirectory() as tmp:
        cwd = Path(tmp)
        comparison = {}
        template = (HERE / "Slot.xum.in").read_text()
        for width in (1, 8):
            common = None
            group = {}
            for name, (key, _, _) in KINDS.items():
                root = stable if name == "XStored" else HISTORY / "experiments/stdlib"
                source = root / "std" / f"{name}.xdl"
                shape = signature(cwd, compiler, source, width)
                if common and shape != common:
                    raise ValueError("port or clock/reset contract differs")
                common = shape
                (cwd / "Slot.xdl").write_text(template.replace("KEY", key).replace("COMPONENT", name))
                cmd = [compiler, "Slot.xdl", "--library-root", root, "-P", f"W={width}"]
                group[name] = dict(source=sha(source), **simulate(cwd, cmd, name, width))
            comparison[str(width)] = dict(interface=common, cases=group)
        return comparison


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--kit", type=Path, default=ROOT / "target/v101/revised/published-download/kit")
    ap.add_argument("--compiler", type=Path, default=ROOT / "target/v101/revised/matrix/default/release/xdl")
    ap.add_argument("--write", type=new_report, metavar="NEW_FILE")
    args = ap.parse_args()
    kit, local = args.kit.resolve(), args.compiler.resolve()
    cases = audit(kit / "xdl", kit / "stdlib")
    with release_tree() as tree:
        if audit(local, tree / "stdlib") != cases:
            raise ValueError("release and ordinary build disagree")
    report = dict(kit=sha(kit / "xdl"), ordinary=sha(local), cases=cases,
                  yosys=run(ROOT, "yosys", "-V").strip(),
                  iverilog=run(ROOT, "iverilog", "-V").splitlines()[0])
    if args.write:
        save_report(args.write, json.dumps(report, indent=2, sort_keys=True) + "\n")
    elif report != json.loads(REPORT.read_text()):
        raise ValueError("archived evidence or tool versions differ")
    print("PASS: two builds, three components, two widths, 48 synthesized replays")


if __name__ == "__main__":
    main()
