"""User-facing checks of specialization, actual IP replacement and independent views."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

COMPILER = os.environ.get("XUMI_COMPILER", "target/release/xumi")
BLINK = Path("examples/blink")
TOP = BLINK / "compare/Blink.xum"
SV = BLINK / "compare/Blink.sv"


@unittest.skipUnless(all(map(shutil.which, [COMPILER, "iverilog", "vvp", "yosys"])),
                     "requires Xumi, Yosys, Icarus and vvp")
class RtlIp(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="IP 外部 ")
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.rtl = self.work / "existing design.sv"
        self.model = self.work / "model.xum"
        self.out = self.work / "bound.v"

    def invoke(self, code, *args, module="ip"):
        proc = subprocess.run([sys.executable, "-m", "xumi_tools", "rtl_ip", "--compiler", COMPILER,
                               "--module", module, "--rtl", self.rtl, *args],
                              check=False, capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, code, proc.stderr + proc.stdout)
        return json.loads(proc.stdout)

    def test_top_alias_and_no_overwrite(self):
        self.rtl.write_bytes(SV.read_bytes())
        self.assertEqual(self.invoke(0, "-P", "CLK_HZ=12", module="Blink")["parameters"],
                         {"BLINK_HZ": 2, "CLK_HZ": 12})
        self.assertEqual(self.invoke(0, TOP, module="Blink")["status"], "checked")
        args = (TOP, "-P", "CLK_HZ=12", "--sim", BLINK / "cycle.jsonl", "--out", self.out)
        report = self.invoke(0, *args, module="Blink")
        self.assertEqual((report["status"], report["samples"], report["top"]),
                         ("sampled", 7, "xumi_bound_Blink"))
        lines = self.out.read_text().splitlines()
        self.assertIn("Blink #(.BLINK_HZ(2), .CLK_HZ(12)) physical", lines[report["binding_line"]-1])
        self.assertFalse(any("always" in line for line in lines))
        self.out.write_text("user output\n")
        self.assertIn("File exists", self.invoke(2, *args, module="Blink")["error"])
        self.assertEqual(self.out.read_text(), "user output\n")

    def test_parameter_truncation_and_port_range(self):
        self.rtl.write_text("module ip #(parameter [1:0] W=1)(input [W-1:0] a, "
                            "output [W-1:0] y); assign y=a; endmodule")
        report = self.invoke(0, "-P", "W=3")
        self.assertEqual(report["ports"]["a"], dict(width=3, direction="input", signed=False))
        for flags in [("-P", "W=5"), ("-P", "D=1"), ("-P", "W=3", "-P", "W=3")]:
            self.assertIn("E_PARAM", self.invoke(2, *flags)["error"])
        self.assertIn("E_NAME", self.invoke(2, module="ip; stat")["error"])
        self.rtl.write_text("module ip(input [0:3] a, output [3:0] y); assign y=a; endmodule")
        self.assertIn("E_PORT", self.invoke(2)["error"])

    def test_pin_identity_and_reused_leaf(self):
        self.rtl.write_text("module ip(input [7:0] a, output [7:0] y); assign y=a; endmodule")
        self.model.write_text("module leaf(in a:Word,out y:Word){struct Word{x:uint[8]} drive y=a}")
        self.assertIn("E_PORT", self.invoke(2, self.model)["error"])
        self.model.write_text("module leaf(in a:uint[8],out y:uint[8]){drive y=a}")
        parent = self.work / "double.xum"
        parent.write_text("module double(in d:uint[8],out q:uint[8]){inst m=leaf(a=d) "
                          "inst n=leaf(a=m.y) drive q=n.y}")
        for site in ("double", "double.m", "double.missing"):
            report = self.invoke(2, parent, "--lib", self.model, "--instance", site)
            self.assertIn("E_SCOPE", report["error"])

    def test_source_and_netlist_can_disagree(self):
        self.model.write_text("module leaf(in a:bit,out y:bit){drive y=a}")
        vectors = self.work / "rows.jsonl"
        vectors.write_text('{"inputs":{"a":0},"expect":{"y":0}}\n'
                           '{"inputs":{"a":1},"expect":{"y":1}}\n')
        for branch, view in [("ifdef", "synth"), ("ifndef", "rtl")]:
            self.rtl.write_text(f"""module ip(input a,output y);
`{branch} SYNTHESIS
assign y=1'b0;
`else
assign y=a;
`endif
endmodule
""")
            report = self.invoke(1, self.model, "--sim", vectors, "--out", self.out)
            self.assertEqual(report["first"], dict(sample=2, phase="after", signal="y",
                                                   expected=1, actual=0, view=view, inputs={"a": 1}))
            self.assertFalse(self.out.exists())
        vectors.write_text('{"inputs":{"a":1},"expect":{"y":0}}\n')
        self.assertIn("E_MISMATCH", self.invoke(2, self.model, "--sim", vectors)["error"])

    def test_wrong_clock_is_rejected_before_replay(self):
        self.rtl.write_text(SV.read_text().replace("posedge", "negedge"))
        self.assertIn("unsupported clock", self.invoke(2, TOP, module="Blink")["error"])
