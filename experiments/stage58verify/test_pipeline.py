"""Check lane contracts, deliberately hidden state errors and full-output verification."""
from copy import deepcopy
import os
from pathlib import Path
from shutil import copytree, which
from tempfile import TemporaryDirectory
import tomllib
import unittest

from xumi_tools.bind.schema import binding
from xumi_tools.bind.verify import testbench, verify
from ..stage54bind import run
from ..stage54bind.trials import bind

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "examples/stage58"
LOCAL = SOURCE / "local"
EXE = Path(os.environ.get("XUMI_COMPILER", ROOT / "target/release/xumi")).resolve()
PACKAGE = tomllib.loads((LOCAL / "package.toml").read_text())


class Declaration(unittest.TestCase):
    def test_roles_and_dimensions(self):
        pair = PACKAGE["bindings"]["pair"]
        binding(pair, PACKAGE["files"])
        for key, value in (
            ("state_bits", 3), ("latency", 0), ("latency", True),
            ("behavior.enable", "rst"), ("behavior.reset", "d"),
            ("behavior.lanes.tag_q.data", "d"), ("behavior.lanes.tag_q.data", "ce"),
            ("behavior.lanes.q.reset_value", 2), ("behavior.lanes.q.reset_value", True),
            ("behavior.lanes.q", None), ("behavior.lanes.extra", {}), ("behavior.lanes", []),
            ("behavior.lanes.q.enable", "ce"), ("inputs.tag", 2), ("inputs.extra", 1),
        ):
            with self.subTest(key=key, value=value):
                spec = deepcopy(pair)
                target = spec
                *path, field = key.split(".")
                for name in path:
                    target = target[name]
                target[field] = value
                with self.assertRaisesRegex(ValueError, "E_BIND"):
                    binding(spec, PACKAGE["files"])

    def test_state_and_enumeration_limits_are_independent(self):
        spec = deepcopy(PACKAGE["bindings"]["delay"])
        spec.update(latency=32768, state_bits=65536)
        binding(spec, PACKAGE["files"])
        with self.assertRaisesRegex(ValueError, "E_SIM: exhaustive verification"):
            testbench(spec, {}, "", "", "")
        spec.update(latency=32769, state_bits=65538)
        with self.assertRaisesRegex(ValueError, "E_BIND"):
            binding(spec, PACKAGE["files"])


@unittest.skipUnless(EXE.is_file(), "requires Xumi")
class Stages(unittest.TestCase):
    def test_actual_ir(self):
        for old, new in (
            ("drive q = tail", "drive q = head"),
            ("drive q = tail", "drive q = tail_tag"),
            ("next head = ce ? d", "let alias = d\n        next head = ce ? alias"),
            ("ce ? head : tail", "ce ? head_tag : tail"),
            ("ce ? head : tail", "ce ? head : head"),
            ("ce ? head : tail", "ce ? tail : tail"),
            ("ce ? d : head", "ce ? tag : head"),
            ("ce ? d : head", "d"),
            ("ce ? d : head", "tag ? d : head"),
            ("head: bit = 0", "head: bit = 1"),
            ("next head =", "reg extra: bit = 0\n        next extra = tail\n        next head ="),
        ):
            with self.subTest(new=new), TemporaryDirectory() as tmp:
                work = Path(tmp)
                local = copytree(LOCAL, work / "cells")
                path = local / "TagPipe.xum"
                text = path.read_text()
                self.assertIn(old, text)
                path.write_text(text.replace(old, new))
                err = bind(EXE, SOURCE / "Tagged.xum", work / "out", "lab", [local],
                           verify=False, error="E_CONTRACT")
                native = run(EXE, SOURCE / "Tagged.xum", "--extension", local, "--device", "lab",
                             "--emit", "binding", error="E_CONTRACT")
                for diagnostic in (err, native):
                    self.assertIn("Tagged.pipe", diagnostic)
                    self.assertIn("TagPipe.xum", diagnostic)


@unittest.skipUnless(EXE.is_file() and which("vvp") and which("iverilog"), "requires Xumi and Icarus")
class Digital(unittest.TestCase):
    def test_known_history_and_control_combinations(self):
        for top, count in (("Tagged", 256), ("Falling", 512)):
            with self.subTest(top=top), TemporaryDirectory() as tmp:
                report = bind(EXE, SOURCE / f"{top}.xum", Path(tmp) / "out", "lab", [LOCAL])
                entry, = report["definitions"].values()
                self.assertEqual(entry["verification"], dict(status="passed", cases=count))

    def test_unequal_lanes_and_different_declaration_orders(self):
        spec = deepcopy(PACKAGE["bindings"]["pair"])
        spec["inputs"]["d"] = 2
        spec.update(outputs={"tag_q": 1, "q": 2}, state_bits=6)
        spec["behavior"]["lanes"]["q"]["reset_value"] = 2
        binding(spec, PACKAGE["files"])
        header = """module Dual(input clk, rst, ce, tag, input [1:0] d,
                       output tag_q, output [1:0] q);
"""
        original = header + """
reg [2:0] a,b;
always @(posedge clk)
    if (rst) begin a <= 6; b <= 6; end
    else if (ce) begin a <= {tag,d}; b <= a; end
assign {tag_q,q} = b;
endmodule
"""
        replacement = header + "Cell impl(clk,rst,ce,{d,tag},{q,tag_q}); endmodule\n"
        with TemporaryDirectory() as tmp:
            model = Path(tmp) / "Cell.v"
            model.write_text("""module Cell(input c,r,e, input [2:0] d, output [2:0] q);
reg [5:0] pipe;
always @(posedge c)
    if (r) pipe <= 6'b101101;
    else if (e) pipe <= {pipe[2:0],d};
assign q = pipe[5:3];
endmodule
""")
            names = {name: name for name in spec["inputs"] | spec["outputs"]}
            result = verify(spec, names, original, replacement, "Dual", model)
            self.assertEqual(result, dict(status="passed", cases=2048))

    def test_hidden_first_stage_failures(self):
        # The first two mutations leave the output correct on the faulty edge.
        # Only a later advance reveals corruption. The last checks between edges.
        for old, new in (
            ("tail <= head;\n        end", "tail <= head;\n        end else head <= ~head;"),
            ("head <= 2'b10;", "if (EN) head <= 2'b10;"),
            ("posedge CK", "posedge CK or posedge CLR"),
        ):
            with self.subTest(new=new), TemporaryDirectory() as tmp:
                work = Path(tmp)
                local = copytree(LOCAL, work / "cells")
                model = local / "LabTagged.v"
                text = model.read_text()
                self.assertIn(old, text)
                model.write_text(text.replace(old, new))
                err = bind(EXE, SOURCE / "Tagged.xum", work / "out", "lab", [local], error="E_SIM")
                self.assertIn("case=", err)

    def test_matching_duts_cannot_override_the_specification(self):
        # Check that the queue oracle actually runs. Both DUTs are correct for
        # the original reset value, then simulate them with a different expected value.
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            report = bind(EXE, SOURCE / "Falling.xum", out, "lab", [LOCAL], verify=False)
            entry, = report["definitions"].values()
            entry["behavior"]["lanes"]["q"]["reset_value"] = 1
            model = (out / "model.v").read_text()
            bound = (out / "bound.v").read_text()
            module = model.split("(", 1)[0].split()[1]
            with self.assertRaisesRegex(ValueError, "Xumi history="):
                verify(entry, entry["ports"], model, bound.split("endmodule", 1)[0] + "endmodule\n",
                       module, entry["model"]["path"])
