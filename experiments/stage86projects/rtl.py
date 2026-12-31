"""Independent dual RTL replay at the public interface."""
import subprocess

from xumi_tools.coverage import require


def replay(root, artifacts, rows, ivl):
    data = []
    expected = []
    for i, row in enumerate(rows, 1):
        pins = row["inputs"]
        bits = "".join(f"{pins[k]:0{n}b}" for k, n in (
            ("rst", 1), ("valid_in", 1), ("sample", 8), ("profile", 2), ("ready_out", 1)))
        data.append(bits)
        for key in ("before", "expect"):
            if key in row:
                obs = row[key]
                expected.append(f"{i} {key} {obs['ready_in']} {obs['valid_out']} "
                                f"{obs['record_out']} {obs['position']}")
    (root/"inputs.mem").write_text("\n".join(data)+"\n")
    (root/"tb.v").write_text(f"""module tb;
  reg clk, rst, valid_in, ready_out;
  reg [7:0] sample;
  reg [1:0] profile;
  wire ready_in, valid_out;
  wire [17:0] record_out;
  wire [7:0] position;
  reg [12:0] patterns [1:{len(rows)}];
  integer i;
  Capture dut(clk, rst, valid_in, sample, profile, ready_out, ready_in, valid_out, record_out, position);
  initial begin
    $readmemb("inputs.mem", patterns);
    clk = 0;
    for (i = 1; i <= {len(rows)}; i = i+1) begin
      {{rst, valid_in, sample, profile, ready_out}} = patterns[i];
      #1;
      if (i > 1) $display("%0d before %0d %0d %0d %0d", i, ready_in, valid_out, record_out, position);
      #1 clk = 1;
      #1 $display("%0d expect %0d %0d %0d %0d", i, ready_in, valid_out, record_out, position);
      #1 clk = 0;
      #1;
    end
  end
endmodule
""")
    for fmt, dialect in (("v", "-g2005"), ("sv", "-g2012")):
        path = f"dut.{fmt}"
        (root/path).write_text(artifacts[fmt])
        flags = ["iverilog", dialect] + (["-B", ivl] if ivl else [])
        runner = ["vvp"] + (["-M", ivl] if ivl else [])
        for command in ([*flags, "-tnull", path], [*flags, "-o", "test", path, "tb.v"],
                        [*runner, "test"]):
            process = subprocess.run(command, cwd=root, capture_output=True, timeout=15, text=True)
            require(not process.returncode and not process.stderr, process.stderr)
        for actual, wanted in zip(process.stdout.splitlines(), expected, strict=True):
            require(actual == wanted, (fmt, actual, wanted))
