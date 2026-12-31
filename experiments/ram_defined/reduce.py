"""Reduce the historical high bit to one enabled FF and one Yosys pass."""
import json

from ..stage5.runner import edit
from ..stage7a.runner import invoke, success
from ..stage8b.simulation import trace
from ..stage8b.storage.oracle import word
from ..syntax.verify_rtl import run
from . import HERE


def reduce_bit(work, compiler):
    source = (HERE / "OneBit.xum").read_text()
    results = {}
    for mode in ("unwritten", "variable", "empty"):
        text = source
        command = [compiler, "OneBit.xum"]
        if mode == "variable":
            text = edit(edit(text, "in we: bit", "in d: uint[1], in we: bit"),
                        "write cells(0, 0,", "write cells(0, d,")
        if mode == "empty":
            text = edit(text, "depth 1", "depth 1 init EMPTY")
            (work / "empty.hex").write_text("0\n")
            command += ["--image", "EMPTY=empty.hex"]
        (work / "OneBit.xum").write_text(text)
        gates = success(invoke(work, command, "--emit", "gates"))
        (work / "dut.il").write_text(gates)
        run(work, "yosys", "-q", "-p",
            "read_rtlil dut.il; write_json before.json; write_verilog -noattr before.v; "
            "opt_dff; write_json after.json; write_verilog -noattr after.v")
        pins = [dict(rst=1, we=1), dict(rst=0, we=0), dict(rst=0, we=1)]
        if mode == "variable":
            pins = [dict(p, d=0) for p in pins]
        rows = [dict(inputs=p,
                     before=dict(q=word(0, int(mode == "empty"))),
                     after=dict(q=word(0, int(mode == "empty" or i == 2))))
                for i, p in enumerate(pins)]
        (work / "events.jsonl").write_text(trace.stimuli(rows))
        actual = success(invoke(work, command, "--events", "events.jsonl", "--known-bits"))
        failure = trace.compare(rows, {"q": 1}, actual)
        if failure:
            raise ValueError(f"{mode} interpreter: {failure}")
        samples = {}
        for phase in ("before", "after"):
            module = json.loads((work / (phase + ".json")).read_text())["modules"]["OneBit"]
            flops = [c for c in module["cells"].values() if c["type"] == "$_DFFE_PP_"]
            lane = module["netnames"]["xumi$cells$0"]
            folded = mode != "variable" and phase == "after"
            if folded:
                if flops or lane["bits"] != ["0"]:
                    raise ValueError(f"{mode}: missing constant fold")
            else:
                ff, = flops
                data = module["ports"]["d"]["bits"] if mode == "variable" else ["0"]
                init = "0" if mode == "empty" else None
                if (ff["connections"]["D"] != data or ff["connections"]["Q"] != lane["bits"]
                        or lane["attributes"].get("init") != init):
                    raise ValueError(f"{mode}: wrong state before folding")
            extra = ", .d(1'b0)" if mode == "variable" else ""
            (work / "tb.v").write_text(f"""module tb;
  reg clk, rst, we;
  wire q;
  OneBit dut(.clk(clk), .rst(rst), .we(we), .q(q){extra});
  task cycle;
    begin clk=0; #1; $write("%b", q); clk=1; #1; $write("%b", q); end
  endtask
  initial begin
    rst=1; we=1; cycle;
    rst=0; we=0; cycle;
    we=1; cycle;
  end
endmodule
""")
            run(work, "iverilog", "-g2001", "-s", "tb", "-o", "sim", phase + ".v", "tb.v")
            bits = run(work, "vvp", "sim").strip()
            if bits != ("000000" if folded or mode == "empty" else "xxxxx0"):
                raise ValueError(f"{mode} {phase}: {bits}")
            samples[phase] = dict(enabled_flops=len(flops), bits=bits)
        results[mode] = samples
    return results
