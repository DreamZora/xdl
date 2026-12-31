"""A common timed SystemVerilog bench, with no reference values in the DUT process."""

from pathlib import Path
from shutil import which

CLOCK = Path(__file__).with_name("clock.c").resolve()


def bench(case, n):
    width = sum(case.outputs.values())
    old = "{" + ", ".join(case.outputs) + "}"
    sync = "rst" in case.inputs
    inputs = "{" + ", ".join(case.inputs) + "}"
    ports = [f"logic [{w-1}:0] {k};" for k, w in case.inputs.items()]
    ports.extend(f"wire [{w-1}:0] {k};" for k, w in case.outputs.items())
    sample = f"if (i > 0) prior = {old}; clk = 1; #1;" if sync else ""
    return f"""module tb;
`ifdef VERILATOR
  import "DPI-C" function void xumi_mark();
`else
  task xumi_mark;
    $xumi_mark;
  endtask
`endif
  {' '.join(ports)}
  {'logic clk = 0;' if sync else ''}
  {case.top} dut(.*);
  logic [{sum(case.inputs.values())-1}:0] pins [0:{n-1}];
  logic [{2*width-1}:0] results [0:{n-1}];
  logic [{width-1}:0] prior;
  integer count;
  initial begin
    count = $test$plusargs("short") ? 2 : {n};
    xumi_mark();
    if (count == 2) $readmemb("short.txt", pins, 0, 1);
    else $readmemb("pins.txt", pins);
    xumi_mark();
    for (int i=0; i<count; i=i+1) begin
      {inputs} = pins[i];
      #1;
      prior = '0;
      {sample}
      results[i] = {{prior, {old}}};
      {'clk = 0; #1;' if sync else ''}
    end
    xumi_mark();
    for (int i=0; i<count; i=i+1) $display("%b", results[i]);
    $display("end %0d", count);
    $fflush();
    xumi_mark();
    $finish;
  end
endmodule
"""


def build_clock(directory):
    include = Path(which("iverilog")).resolve().parents[1] / "include/iverilog"
    return ["cc", "-fPIC", "-shared", "-O2", "-DXUMI_VPI", "-I", str(include),
            str(CLOCK), "-o", str(directory / "clock.vpi")]


def commands(engine, directory, jobs):
    if engine == "icarus":
        return (["iverilog", "-g2012", "-tnull", "dut.sv"],
                ["iverilog", "-g2012", "-s", "tb", "-o", "test.vvp", "dut.sv", "tb.sv"],
                ["vvp", "-M", str(directory), "-m", "clock", "test.vvp"])
    if engine == "verilator":
        return (["verilator", "--lint-only", "dut.sv"],
                ["verilator", "--binary", "--timing", "--threads", "1", "-j", str(jobs),
                 "--top-module", "tb", "dut.sv", "tb.sv", str(CLOCK)],
                ["./obj_dir/Vtb"])
    raise ValueError(engine)
