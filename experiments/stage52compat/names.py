"""Use each spelling with the former grammar, including member and alias positions."""
WORDS = "fn return struct enum pack enum_valid interface sink source for shl shr sar repeat umul smul".split()
RESERVED = ("if", "else")
FORMS = {
    "module": "module NAME(in x: bit, out y: bit) { drive y=x }",
    "param": "module X[NAME: pos = 3](in x: uint[NAME], out y:uint[NAME]) { drive y=x }",
    "input": "module X(in NAME:uint[3], out y:uint[3]) { drive y=NAME }",
    "output": "module X(in x:uint[3], out NAME:uint[3]) { drive NAME=x }",
    "const": "module X(in x:uint[3], out y:uint[3]) { const NAME=1 drive y=x +% NAME }",
    "let": "module X(in x:uint[3], out y:uint[3]) { let NAME=x drive y=NAME }",
    "typed": "module X(in x:uint[3], out y:uint[3]) { let NAME:uint[3]=x drive y=NAME }",
    "not": "module X(in NAME:bit, out y:bit) { drive y=!NAME }",
    "mux": "module X(in NAME:bit, out y:bit) { drive y=NAME ? NAME : !NAME }",
    "reg": ("module X(in c:clock,in z:bit,in x:bit,out y:bit) { sync rising(c) reset high(z) {"
            " reg NAME:bit=0 next NAME=x drive y=NAME }}"),
    "domain": ("module X(in c:clock,in z:reset,in x:bit @NAME,out y:bit @NAME) {"
               " domain NAME=rising(c) reset sync high(z) sync NAME {reg q:bit=0 next q=x drive y=q}}"),
    "clk": ("module X(in NAME:clock,in z:bit,in x:bit,out y:bit) { sync rising(NAME) reset high(z) {"
            " reg q:bit=0 next q=x drive y=q }}"),
    "inst": "module X(in x:bit,out y:bit) { inst NAME=Cell(d=x) drive y=NAME.q }",
    "child": "module X(in x:bit,out y:bit) { inst u=NAME(d=x) drive y=u.q }",
    "child_in": "module X(in x:bit,out y:bit) { inst u=Cell(NAME=x) drive y=u.q }",
    "child_out": "module X(in x:bit,out y:bit) { inst u=Cell(d=x) drive y=u.NAME }",
    "child_param": "module X(in x:bit,out y:bit) { inst u=Cell[NAME=2](d=x) drive y=u.q }",
    "alias": "import pkg.core as NAME module X(in x:bit,out y:bit) {inst u=NAME.Cell(d=x) drive y=u.q}",
    "key": "import pkg.NAME as K module X(in x:bit,out y:bit) {inst u=K.Cell(d=x) drive y=u.q}",
    "mem": ("module X(in c:clock,in z:bit,in x:uint[1],out y:uint[8]) { sync rising(c) reset high(z) {"
            " ram NAME:uint[8] depth 2 port r=read_old(NAME,x,1) write NAME(x,3,1,255) drive y=r }}"),
}
CELL = "module Cell(in d:bit, out q:bit) { drive q=d }"
CHILDREN = {
    "inst": CELL, "child": CELL.replace("Cell", "NAME"),
    "child_in": "module Cell(in NAME:bit,out q:bit) { drive q=NAME }",
    "child_out": "module Cell(in d:bit,out NAME:bit) { drive NAME=d }",
    "child_param": CELL.replace("Cell(", "Cell[NAME:pos=1]("),
}


def prepare(root, role, word):
    (root / "X.xdl").write_text(FORMS[role].replace("NAME", word))
    request = dict(top="X.xdl")
    if role in CHILDREN:
        (root / "Cell.xdl").write_text(CHILDREN[role].replace("NAME", word))
        request["libs"] = ["Cell.xdl"]
    if role in {"key", "alias"}:
        (root / "Cell.xdl").write_text(CELL)
        (root / "lib.xdl").write_text('library Pkg {export Cell from "Cell.xdl"}')
        key = "pkg.core" if role == "alias" else "pkg." + word
        request["libraries"] = {key: "lib.xdl"}
    return request
