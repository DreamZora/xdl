"""Compare unmodified upstream PE instances with the independent event oracle."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..__main__ import REVISION, digest, run, snapshot
from .oracle import INPUTS, OUTPUTS, SEED, vectors

# Two cuts through the upstream array. Only activations travel right, and
# only partial sums travel down. No adapter stores data or selects a column.
WIRING = {
    "Pe": """pe cell0(.*);""",
    "PeRow": """
  pe left_cell(.clk, .rst_n, .load_weight(load0), .weight_in,
      .act_in, .psum_in(psum0),
      .act_out(act_out0), .psum_out(psum_out0), .dbg_weight(dbg_weight0));
  pe right_cell(.clk, .rst_n, .load_weight(load1), .weight_in,
      .act_in(act_out0), .psum_in(psum1),
      .act_out(act_out1), .psum_out(psum_out1), .dbg_weight(dbg_weight1));""",
    "PeColumn": """
  pe upper_cell(.clk, .rst_n, .load_weight, .weight_in(weight0),
      .act_in(act0), .psum_in,
      .act_out(act_out0), .psum_out(psum_out0), .dbg_weight(dbg_weight0));
  pe lower_cell(.clk, .rst_n, .load_weight, .weight_in(weight1),
      .act_in(act1), .psum_in(psum_out0),
      .act_out(act_out1), .psum_out(psum_out1), .dbg_weight(dbg_weight1));""",
}


def probe(top, count):
    inputs = INPUTS[top]
    pins = inputs | OUTPUTS[top]
    declarations = "\n".join(f"  logic [{w-1}:0] {name};" for name, w in pins.items())
    read = " ".join(["%h"] * len(inputs))
    write = " ".join(["%h"] * len(pins))
    return f"""module {top}Probe(output bit done);
{declarations}
  {WIRING[top]}
  integer src, dest;
  initial begin
    src = $fopen("{top}.in", "r");
    dest = $fopen("{top}.out", "w");
    if (src == 0 || dest == 0) $fatal(1, "{top} files");
    clk = 0;
    rst_n = 1;
    for (int i = 1; i <= {count}; i++) begin
      #1;
      if ($fscanf(src, "{read}", {', '.join(inputs)}) != {len(inputs)})
        $fatal(1, "{top} input %0d", i);
      #1;
      $fdisplay(dest, "%0d {write}", i, {', '.join(pins)});
    end
    $fdisplay(dest, "DONE");
    $fclose(src);
    $fclose(dest);
    done = 1;
  end
endmodule
"""


def compare(top, rows, lines):
    """Require the complete trace and echoed stimulus even after a first difference."""
    if not rows or len(lines) != len(rows) + 1 or lines[-1] != "DONE":
        raise ValueError(f"{top}: incomplete or extra upstream observations")
    pins = INPUTS[top] | OUTPUTS[top]
    first = None
    for i, row in enumerate(rows, 1):
        fields = lines[i - 1].split()
        if len(fields) != len(pins) + 1 or fields[0] != str(i):
            raise ValueError(f"{top}: malformed event {i}")
        expected = row["inputs"] | row["expect"]
        for (pin, width), bits in zip(pins.items(), fields[1:], strict=True):
            if (len(bits) != (width + 3) // 4 or set(bits.lower()) - set("0123456789abcdef")
                    or int(bits, 16) >= 1 << width):
                raise ValueError(f"{top}: bad event {i} {pin}={bits}")
            actual = int(bits, 16)
            if actual != expected[pin]:
                detail = f"{top} event {i} signal={pin} expected={expected[pin]} actual={actual}"
                if pin in INPUTS[top]:
                    raise ValueError("upstream stimulus changed: " + detail)
                if first is None:
                    first = detail
    if first:
        raise ValueError(first)


def replay(root, quick):
    cases = {top: list(vectors(top, quick)) for top in WIRING}
    for top, rows in cases.items():
        (root / f"{top}.in").write_text("".join(
            " ".join(f"{row['inputs'][name]:x}" for name in INPUTS[top]) + "\n" for row in rows))
    # One Verilator build. The three probes have separate clocks and reset.
    testbench = root / "replay.sv"
    testbench.write_text("".join(probe(top, len(rows)) for top, rows in cases.items()) + """
module replay;
  wire single_done, row_done, column_done;
  PeProbe single_pe(single_done);
  PeRowProbe row_pe(row_done);
  PeColumnProbe column_pe(column_done);
  initial begin
    wait (single_done && row_done && column_done);
    $finish;
  end
endmodule
""")
    run(root, "verilator", "--binary", "--timing", "-j", "3", "--top-module", "replay",
        "rtl/pe.sv", "replay.sv")
    run(root, "obj_dir/Vreplay")
    results = {}
    for top, rows in cases.items():
        output = root / f"{top}.out"
        compare(top, rows, output.read_text().splitlines())
        results[top] = dict(events=len(rows), stimulus_sha256=digest(root / f"{top}.in"),
                            trace_sha256=digest(output))
    return dict(cases=results, testbench_sha256=digest(testbench))


def run_upstream(upstream: Path, quick: bool = False) -> dict:
    with TemporaryDirectory(prefix="tiny-tpu-pe-") as work:
        root = Path(work)
        files = snapshot(upstream, root)
        return dict(revision=REVISION, source="https://github.com/tinycomputers/tiny-tpu",
                    license="MIT", upstream_sha256={p: files[p] for p in
                                                   ("LICENSE", "rtl/pe.sv", "rtl/systolic_array.sv")},
                    quick=quick, seed=SEED, verilator=run(root, "verilator", "--version"),
                    **replay(root, quick))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", required=True, type=Path)
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    report = json.dumps(run_upstream(args.upstream, args.quick), indent=2, sort_keys=True) + "\n"
    if args.json:
        args.json.write_text(report)
    print(report, end="")


if __name__ == "__main__":
    main()
