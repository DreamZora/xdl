"""Exercise clocked leaves without a declared period and extension source permissions."""
import argparse
from pathlib import Path
import tempfile
from shutil import copytree

from . import EXAMPLE, LOCAL, require
from .trials import bind, edit


def falling(compiler, work):
    local = work/"pair"
    local.mkdir()
    (local/"package.toml").write_text("""schema = 1
name = "local.cells"
version = "1.0.0"
[files]
index = "Logic.xum"
register = "SampleReg.xum"
model = "LabReg.v"
[libraries]
logic = "index"
[bindings.reg]
logical = "local.cells.logic.SampleReg"
device = "lab"
cell = "LabReg"
model = "model"
parameters = {}
inputs = { clk = 1, rst = 1, data = 2 }
outputs = { q = 2 }
latency = 1
state_bits = 2
behavior = { kind = "register", clock = "clk", data = "data", output = "q", edge = "falling", reset = "rst", polarity = "low", reset_value = 3, priority = "reset" }
input_pins = { CK = "clk", CLR = "!rst", D = "data" }
output_pins = { Q = "q" }
""")
    (local/"Logic.xum").write_text('library Logic { export SampleReg from "SampleReg.xum" }\n')
    header = "(in clk: clock, in rst: bit, in data: uint[2], out q: uint[2]) {\n    sync falling(clk) reset low(rst) {\n"
    (local/"SampleReg.xum").write_text("module SampleReg"+header+"""        reg stored: uint[2] = 3
        next stored = data
        drive q = stored
    }
}
""")
    (local/"LabReg.v").write_text("""module LabReg(input wire CK, CLR, input wire [1:0] D, output reg [1:0] Q);
    always @(negedge CK) if (CLR) Q <= 3; else Q <= D;
endmodule
""")
    source = work/"Top.xum"
    source.write_text("import local.cells.logic as M\nmodule Top"+header+"""        inst stage = M.SampleReg(clk = clk, rst = rst, data = data)
        drive q = stage.q
    }
}
""")
    report = bind(compiler, source, work/"falling", "lab", [local])
    entry, = report["definitions"].values()
    site = report["instances"]["Top.stage"]
    require(entry["verification"] == dict(status="passed", cases=32), "missing two-bit transition")
    line = (work/"falling"/"bound.v").read_text().splitlines()[site["rtl_line"]-1]
    require("// xumi:1:8 local.cells.logic.SampleReg" in line, "lost source declaration")
    require(site["clock"]["root_port"] == "clk" and site["clock"]["status"] == "unconstrained",
            "missing unconstrained clock")
    edit(local/"LabReg.v", "negedge", "posedge")
    bind(compiler, source, work/"wrong_edge", "lab", [local], error="E_SIM")


def visibility(compiler, work):
    local = copytree(LOCAL, work/"local")
    top = EXAMPLE/"Bank.xum"
    # A member read via a declared index still needs its own file entry.
    index = local/"package.toml"
    original = index.read_text()
    edit(index, 'grant = "Gate.xum"', "")
    bind(compiler, top, work/"missing", "lab", [local], error="E_EXTENSION")
    index.write_text(original)

    other = work/"other"
    other.mkdir()
    (other/"package.toml").write_text("""schema = 1
name = "shared.cells"
version = "1.0.0"
[files]
index = "Shared.xum"
extra = "Flag.xum"
[libraries]
logic = "index"
""")
    (other/"Shared.xum").write_text('library Shared { export Flag from "Flag.xum" }\n')
    (other/"Flag.xum").write_text('module Flag(in d: bit, out q: bit) { drive q = d }\n')
    lane = local/"Lane.xum"
    body = lane.read_text().replace(
        "drive q = stage.q", "inst check = Shared.Flag(d = stage.q)\n        drive q = check.q")
    dependency = '\n[dependencies]\n"shared.cells" = "../other"\n'
    for style, statement in (("logical", "import shared.cells.logic as Shared"),
                             ("relative", 'import Shared from "../other/Shared.xum"')):
        lane.write_text(statement+"\n"+body)
        index.write_text(original)
        # Both packages are visible to the caller, but not to each other.
        error = bind(compiler, top, work/style, "lab", [local, other], error="E_EXTENSION")
        require("Lane.xum" in error and "Shared.xum" in error, error)
        index.write_text(original+dependency)
        result = bind(compiler, top, work/style, "lab", [local])
        require(len(result["instances"]) == 3 and "shared.cells" not in result["lock"]["roots"]
                and "shared.cells" in result["lock"]["packages"], "leaked private dependency")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    args = cli.parse_args()
    with tempfile.TemporaryDirectory(prefix="xumi bind checks ") as tmp:
        work = Path(tmp)
        falling(args.compiler.resolve(), work)
        visibility(args.compiler.resolve(), work)
    print("32 falling transitions, 2 private dependencies restored, 4 rejections")


if __name__ == "__main__":
    main()
