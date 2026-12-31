"""Simulate Blink with Icarus and synthesize its default and wide cases with Yosys."""

import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


from .cases_blink import HALF_PERIODS, parameters, trace

ROOT = Path(__file__).resolve().parents[2]


def testbench(n):
    # Explicit samples keep the oracle independent of Verilog integer widths.
    calls = []
    if n <= 9:
        for ins, outs in trace(n):
            calls.append(f"tick({ins['rst']}, {outs['led']});")
    else:
        # Skip idle cycles. Seed only the counter, never the LED or its expected value.
        width = (n - 1).bit_length()
        seed = f"dut.count = {width}'d{n - 2};"
        calls = [
            "tick(1, 0); tick(0, 0);",
            f'if ($bits(dut.count) < {width}) $fatal(1, "counter too narrow");',
            seed, "tick(0, 0); tick(0, 1); tick(0, 1);",
            seed, "tick(0, 1); tick(0, 0); tick(0, 0);",
            seed, "tick(0, 0); tick(1, 0); tick(0, 0);",
        ]
    return """
module tb;
    logic clk = 0, rst, previous;
    wire led;
    integer edge_no = 0;
    Blink dut(.clk(clk), .rst(rst), .led(led));

    task tick(input logic reset, input logic expected);
        edge_no = edge_no + 1;
        rst = reset;
        #1;
        if (edge_no > 1 && led !== previous)
            $fatal(1, "before edge %0d rst=%b led=%b expected=%b", edge_no, rst, led, previous);
        clk = 1;
        #1;
        if (led !== expected)
            $fatal(1, "edge %0d rst=%b led=%b expected=%b", edge_no, rst, led, expected);
        previous = expected;
        clk = 0;
        #1;
    endtask

    initial begin
""" + "\n".join(calls) + """
        $display("PASS");
        $finish;
    end
endmodule
"""


class ToolFailure(RuntimeError):
    def __init__(self, result):
        self.tool = result.args[0]
        self.code = result.returncode
        super().__init__(f"{self.tool} exited with {self.code}\n{result.stdout}")


def run(directory, *args, timeout=30):
    result = subprocess.run(args, cwd=directory, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=timeout)
    if result.returncode:
        raise ToolFailure(result)
    return result.stdout


def target_option(parser):
    parser.add_argument("--target", choices=("sv", "v"), default="sv",
                        help="DUT dialect, SystemVerilog (sv, default) or Verilog-2001 (v)")


def target_arg(description):
    parser = argparse.ArgumentParser(description=description)
    target_option(parser)
    return parser.parse_args().target


def check_language(work, target, stem="dut"):
    # Parse the DUT alone: the SystemVerilog testbench must not relax its dialect.
    language = {"sv": "-g2012", "v": "-g2001"}[target]
    run(work, "iverilog", language, "-tnull", f"{stem}.{target}")


def write_dut(work, rtl, target, stem="dut"):
    (work / f"{stem}.{target}").write_text(rtl)
    check_language(work, target, stem)


def yosys_read(target, stem="dut"):
    mode = {"sv": " -sv", "v": ""}[target]
    return f"read_verilog{mode} {stem}.{target}"


def verify(argv=None):
    from ..example_history import ROOT as original

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("variants", nargs="+", choices=["next", "clocked", "step"])
    target_option(cli)
    args = cli.parse_args(argv)
    variants, target = args.variants, args.target
    missing = [name for name in ("iverilog", "vvp", "yosys") if not shutil.which(name)]
    if missing:
        raise SystemExit("Missing executable(s) on PATH: " + ", ".join(missing))

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        rtl = work / f"blink.{target}"
        for n in HALF_PERIODS:
            params = [arg for k, v in parameters(n).items() for arg in ("-P", f"{k}={v}")]
            (work / "tb.sv").write_text(testbench(n))
            for variant in variants:
                source = original / f"examples/blink/{variant}.xdl"
                try:
                    rtl.unlink(missing_ok=True)
                    run(ROOT, sys.executable, "-m", "experiments.syntax", source, *params,
                        "--emit", target, "-o", rtl)
                    check_language(work, target, "blink")
                    run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", rtl.name, "tb.sv")
                    trace = run(work, "vvp", "sim")
                    if "PASS" not in trace.splitlines():
                        raise RuntimeError(f"testbench did not finish\n{trace}")
                    if n > 9:
                        run(work, "yosys", "-q", "-p", f"{yosys_read(target, 'blink')}; "
                            "synth -top Blink -noabc; check -assert; stat")
                except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
                    raise SystemExit(f"{source} N={n} {' '.join(params)}\n{exc}") from exc
            mode = "full trace" if n <= 9 else "seeded boundaries + synthesis"
            print(f"N={n} ({mode}): {len(variants)} variants passed")


if __name__ == "__main__":
    verify()
