"""Route test on actual emitted Fabric and Bank modules, with marker probes at the SoC boundary."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...stage7d.measure import digest, version
from . import TOP, generate, group, layout, project
from .native import budget, run


def bench(sv, n):
    begin = sv.index("module "+generate.TOP+"(")
    end = sv.index(");", begin)+2
    # Expose every control and all slot bits through the actual 63-bit return wiring.
    code = [sv[begin:end],
            "assign tap = {slot, clk, rst, scan, inject, scan_addr, 38'h14a55aa55a ^ {38{rst}}};",
            "endmodule", sv[sv.index("module Bank"):], "module tb;",
            "reg clk, rst, scan; reg [9:0] scan_addr; reg [10:0] origin;",
            f"wire [62:0] word [0:{n-1}];",
            "Fabric dut(.clk(clk),.rst(rst),.scan(scan),.scan_addr(scan_addr),.origin(origin),",
            ", ".join(f".y{i}(word[{i}])" for i in range(n))+");",
            "integer i, t; reg [10:0] slot; reg [62:0] expected;",
            "initial begin",
            "  for(t=0; t<8; t=t+1) begin",
            "    {clk,rst,scan} = t[2:0]; scan_addr = (t * 173) & 1023; origin = 1; #1;",
            f"    for(i=0; i<{n}; i=i+1) begin",
            "      slot = i + 1;",
            "      expected = {slot,clk,rst,scan,1'b0,scan_addr,38'h14a55aa55a ^ {38{rst}}};",
            '      if (word[i] !== expected) begin $display("route %0d slot %0d", i, word[i][62:52]); $finish; end',
            "    end", "  end", '  $display("ok");', "end", "endmodule"]
    return "\n".join(code)+"\n"


def one(w, compiler, n):
    _, args = project(w, n)
    report = {}
    for swap in (False, True):
        if swap:
            (w/"Fabric.xum").write_text(group(TOP, layout(n), swap=True))
        sv, source = run(w, [compiler, *args, "--emit", "sv"])
        (w/"check.sv").write_text(bench(sv.decode(), n))
        _, compile_cost = run(w, ["iverilog", "-g2012", "-s", "tb", "-o", "tb", "check.sv"])
        data, sim = run(w, ["vvp", "tb"])
        want = b"route 0 slot 2" if swap else b"ok"
        if data.splitlines()[0] != want:
            raise ValueError("incomplete route test")
        report["swap" if swap else "base"] = dict(sv=source, build=compile_cost, sim=sim, result=data.splitlines()[0].decode())
    return report


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--json", type=Path, required=True)
    cli.add_argument("--quick", action="store_true")
    args = cli.parse_args()
    budget()
    compiler = args.compiler.resolve(strict=True)
    result = dict(compiler=digest(compiler), iverilog=version('iverilog', '-V'), cases={})
    for n in ([2] if args.quick else [2, 16, 1537]):
        with TemporaryDirectory() as temp:
            result["cases"][n] = one(Path(temp), compiler, n)
            print(n, flush=True)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")


if __name__ == "__main__":
    main()
