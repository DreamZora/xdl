"""A two-library bit mixer in a new project with two explicit roots."""

TOP = """import demo.panels as P
module Top(in d: uint[3], in m: uint[3], out q: uint[3]) {
    inst stage = P.Merge(d = d, m = m)
    drive q = stage.q
}
"""
PANEL = """import demo.ops as O
module Merge(in d: uint[3], in m: uint[3], out q: uint[3]) {
    inst unit = O.Mix(d = d, m = m)
    drive q = unit.q
}
"""
CELL = """module Mix(in d: uint[3], in m: uint[3], out q: uint[3]) {
    drive q = d ^ m
}
"""
INDEX = 'library Operators { export Mix from "Mix.xum" }\n'
ROOTS = ["甲 目录", "乙 目录"]
PIN = '[libraries]\n"demo.ops" = "甲 目录/demo/ops.xum"\n'
MANIFEST = """version = 1
top = "Top"
source = "Top.xum"
library_roots = ["甲 目录", "乙 目录"]
"""
LEAF = "甲 目录/demo/Mix.xum"
INNER = "甲 目录/demo/Merge.xum"
OTHER = "乙 目录/demo/ops.xum"


def prepare(root):
    for name in ROOTS:
        (root / name / "demo").mkdir(parents=True)
    for name, text in {
        "xumi.toml": MANIFEST,
        "Top.xum": TOP,
        "甲 目录/demo/panels.xum": 'library Panels { export Merge from "Merge.xum" }\n',
        INNER: PANEL,
        "甲 目录/demo/ops.xum": INDEX,
        LEAF: CELL,
    }.items():
        (root / name).write_text(text, encoding="utf-8")
