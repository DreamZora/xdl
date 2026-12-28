"""Isolated, explicit-root library and device package for the 78 delivery check."""

from hashlib import sha256
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
RC = "3ce5676c5fca6ea6b6458741b53cf58985a843a4c4d7447a9ca09dbcdca2b32a"
LIB = "用户 A"
ALT = "用户 B"
PKG = "本地扩展"
DEP = "部件"
ROOT = "generated"
INDEX = "scope/io.xdl"
MEMBER = "scope/Adapter.xdl"
LOCK = "project.lock"
SIGNALS = [(0, 0), (0, 1), (1, 0), (1, 1)]
ORIGINAL = [0, 0, 1, 0]
REVERSED = [0, 1, 0, 0]
TOP = """import scope.io as User
module Panel(in a: bit, in b: bit, out y: bit) {
    inst selector = User.Adapter(left = a, right = b)
    drive y = selector.y
}
"""
ADAPTER = """import flow.logic as P
module Adapter(in left: bit, in right: bit, out y: bit) {
    inst path = P.Filter(x = left, z = right)
    drive y = path.y
}
"""
SWAP = ADAPTER.replace("left, z = right", "right, z = left")
LIBRARY = 'library Taps { export Adapter from "Adapter.xdl" }\n'
PACKAGE = """schema = 1
name = "flow"
version = "1.0.0"

[dependencies]
tone = "../部件"

[files]
index = "entry.xdl"
filter = "Filter.xdl"
pick = "Pick.xdl"
model = "PickCell.v"

[libraries]
logic = "index"

[bindings.pick]
logical = "flow.logic.Pick"
device = "toy"
cell = "PickCell"
model = "model"
parameters = {}
inputs = { flags = 2 }
outputs = { y = 1 }
latency = 0
state_bits = 0
behavior = { kind = "combinational", dependencies = { y = ["flags"] } }
input_pins = { D = ["flags[0]", "flags[1]"] }
output_pins = { Y = "y" }
"""
CROSSED = PACKAGE.replace('"flags[0]", "flags[1]"', '"flags[1]", "flags[0]"')
PICK = """module Pick(in flags: uint[2], out y: bit) {
    drive y = bit_at(flags, 1) & !bit_at(flags, 0)
}
"""
FILTER = """import tone.impl as Aux
module Filter(in x: bit, in z: bit, out y: bit) {
    inst source = Aux.Buffer(d = x)
    inst leaf = Pick(flags = cat(source.q, z))
    drive y = leaf.y
}
"""
DEPENDENCY = """schema = 1
name = "tone"
version = "1.0.0"
[files]
index = "entry.xdl"
buffer = "Buffer.xdl"
[libraries]
impl = "index"
"""
BUFFER = "module Buffer(in d: bit, out q: bit) { drive q = d }\n"
MODEL = """module PickCell(input wire [1:0] D, output wire Y);
    assign Y = D == 2;
endmodule
"""
TESTBENCH = """module tb;
reg a,b;
wire y;
Panel dut(.a(a), .b(b), .y(y));
integer i;
initial begin
    for(i=0;i<4;i=i+1) begin
        {a,b}=i;
        #1;
        $display("%b", y);
    end
end
endmodule
"""


def inputs():
    return {
        "Panel.xdl": TOP,
        "test.jsonl": "".join(json.dumps(dict(inputs=dict(a=x, b=y)))+"\n" for x, y in SIGNALS),
        "tb.v": TESTBENCH,
        f"{LIB}/{INDEX}": LIBRARY,
        f"{LIB}/{MEMBER}": ADAPTER,
        f"{ALT}/{INDEX}": LIBRARY,
        f"{ALT}/{MEMBER}": SWAP,
        f"{PKG}/package.toml": PACKAGE,
        f"{PKG}/entry.xdl": 'library Logic { export Filter from "Filter.xdl" export Pick from "Pick.xdl" }\n',
        f"{PKG}/Pick.xdl": PICK,
        f"{PKG}/Filter.xdl": FILTER,
        f"{PKG}/PickCell.v": MODEL,
        f"{DEP}/package.toml": DEPENDENCY,
        f"{DEP}/entry.xdl": 'library Detail { export Buffer from "Buffer.xdl" }\n',
        f"{DEP}/Buffer.xdl": BUFFER,
    }


def create(path):
    path.mkdir(parents=True)
    (path/ROOT).mkdir()
    for name, text in inputs().items():
        file = path/name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def require(condition, label):
    if not condition:
        raise ValueError(label)
