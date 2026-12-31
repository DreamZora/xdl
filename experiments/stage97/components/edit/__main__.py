"""First submissions: readout and one-hot each checked by completion, not by cross-voting."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ....stage78lang import word, require
from ....stage80select import Case, addresses, ternary, unpack
from .. import HERE, compile_xumi
from ..select import cold, engine, options, outputs


def task(n, w):
    pick, decode = Case(n, w), Case(n)
    k = addresses(n)
    case = SimpleNamespace(name="Readout", key="Readout", inputs=pick.inputs,
                           outputs=dict(data_out=w, one_hot=n, valid=1))
    rows = []
    for data in ("0" * (n*w), "1" * (n*w), "".join(word(i+1, w) for i in range(n)),
                 "x" * w + "0" * ((n-1)*w), "01x" * (n*w//3)):
        for index in ternary(k):
            bits = data + index
            lane, hot = pick.expect(bits), decode.expect(index)
            require(lane[-1] == hot[-1], (bits, lane, hot))
            rows.append((bits, lane[:-1] + hot))
    return case, rows


def check(work, compiler, jit, key, lib, style, stage, n, w):
    entry = work / "Readout.xum"
    text = (HERE / "edit" / stage / style / entry.name).read_text()
    entry.write_text(text.replace("import trial.coding", f"import {key}.coding"))
    args = [entry.name]
    if style == "library":
        args += ["--library-root", lib]
    cmd = [compiler, *args]
    ir = json.loads(compile_xumi(work, *cmd, "--emit", "ir"))
    defs = ir.get("definitions", {"Readout": ir})
    top = defs["Readout"]
    if style == "explicit":
        require(not top.get("instances") and "import " not in text, text)
    else:
        for tag, name, params in (("lane", "mux", dict(N=n, W=w)), ("lines", "one_hot_decode", dict(N=n))):
            child = defs[top["instances"][tag]["definition"]]
            require(Path(child["source"]) == lib / key / (name + ".xum") and child["parameters"] == params,
                    child["source"])
        require(set(top["instances"]) == {"lane", "lines"} and all(x in text for x in
                ("drive data_out = lane.data_out", "drive one_hot = lines.one_hot", "drive valid = lane.valid")), text)
    case, rows = task(n, w)
    known = [dict(inputs=unpack(case.inputs, b), expect=unpack(case.outputs, want))
             for b, want in rows if "x" not in b]
    (work / "known.jsonl").write_text("".join(json.dumps(r) + "\n" for r in known))
    widest = max(node["width"] for unit in defs.values() for node in unit["nodes"])
    for mode, exe in (("interpreter", compiler), ("orc", jit)):
        require(engine(work, exe, args, known, mode, widest) == "ok", mode)
    k = addresses(n)
    width = n * w + k
    (work / "ColdReadout.xum").write_text(f"""module ColdReadout(
    in clk: clock, in rst: bit, in payload: uint[{width}], in mask: uint[{width}],
    out data_out: uint[{w}], out one_hot: uint[{n}], out valid: bit) {{
    sync rising(clk) reset high(rst) {{
        reg cold: uint[{width}] = 0
        let pins = payload | (cold & mask)
        inst dut = Readout(words = slice(pins, {width-1}, {k}), index = slice(pins, {k-1}, 0))
        next cold = cold
        drive data_out = dut.data_out
        drive one_hot = dut.one_hot
        drive valid = dut.valid
    }}
}}
""")
    cold(work, compiler, [*args, "--lib", entry.name], case, rows)
    return dict(lines=len(text.splitlines()), nodes=sum(len(d["nodes"]) for d in defs.values()),
                rows=len(rows), known=len(known), cost=outputs(work, cmd, case, rows))


if __name__ == "__main__":
    opts = options()
    report = {}
    for step, n, w in [("start", 4, 3), ("first", 5, 6)]:
        for style in ("explicit", "library"):
            with TemporaryDirectory() as tmp:
                report[step + "/" + style] = check(Path(tmp), *opts, style, step, n, w)
    print(json.dumps(report, sort_keys=True, indent=2))
