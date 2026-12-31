"""Isolated combinational checks for std.numeric.XExtend."""

from itertools import product
import json
from pathlib import Path
from random import Random

from experiments.legacy_release import ROOT
from ..stage13.hardware import logic
from ..stage78lang.replay import bench, call, digest, fingerprint, interpreter, require
from .holdout import oracle

from experiments.holdout import original

HERE = original(Path(__file__).resolve().parents[0])
STD = ROOT/"stdlib"
SOURCE = STD/"trial/XExtend.xdl"
PAIRS = ((8, 1), (8, 3), (16, 3), (32, 2))
CASES = (*PAIRS, (1, 1), (8, 8))
FORMATS = {"sv": "read_verilog -sv", "v": "read_verilog", "rtlil": "read_rtlil", "gates": "read_rtlil"}


def words(w):
    if w <= 8:
        return ["".join(row) for row in product("01x", repeat=w)]
    rng = Random(8080+w)
    result = ["0"*w, "1"*w, "x"*w, "1"+"0"*(w-1), "0"+"1"*(w-1)]
    for bit in range(w):
        for value in "01x":
            result.append("0"*bit+value+"1"*(w-bit-1))
    for alphabet in ("01", "01x"):
        result += ["".join(rng.choices(alphabet, k=w)) for _ in range(512)]
    return list(dict.fromkeys(result))


def replay(work, cmd, inputs, outputs, top, rows):
    (work/"rows.txt").write_text("".join(bits+"\n" for bits, _ in rows))
    (work/"bench.v").write_text(bench(inputs, outputs, top, len(rows)))
    result = {}
    for fmt, read in FORMATS.items():
        source = "dut."+fmt
        (work/source).write_text(call(work, *cmd, "--emit", fmt))
        call(work, "yosys", "-q", "-p",
             f"{read} {source}; hierarchy -check -top {top}; proc; check -assert; "
             "write_verilog -noattr raw.v; synth -flatten -noabc; check -assert; "
             "write_json cells.json; write_verilog -noattr mapped.v")
        result[fmt] = logic(json.loads((work/"cells.json").read_bytes())["modules"][top])
        for rtl in (source if fmt in ("sv", "v") else "raw.v", "mapped.v"):
            flag = "-g2012" if rtl.endswith(".sv") else "-g2005"
            call(work, "iverilog", flag, "-s", "bench", "-o", "sim", rtl, "bench.v")
            trace = call(work, "vvp", "sim").splitlines()
            for line, (bits, expected) in zip(trace, rows, strict=True):
                require("".join(line.split()) == expected, (top, fmt, rtl, bits, line, expected))
    return result


def engines(work, cmd, orc, rows, fault=None):
    (work/"known.jsonl").write_text("".join(json.dumps(dict(inputs=p, expect=q))+"\n" for p, q in rows))
    for engine, program in (("interpreter", cmd[0]), ("orc", orc)):
        result = call(work, program, *cmd[1:], "--sim", "known.jsonl", "--engine", engine,
                      fails=bool(fault))
        if fault:
            require(fault in result, result)
            continue
        lines = [json.loads(line) for line in result.splitlines()]
        require(lines.pop() == dict(status="ok", samples=len(rows), checked=len(rows), engine=engine), engine)
        for line, (_, expected) in zip(lines, rows, strict=True):
            require(line["after"] == expected, (line, expected))


def unit(work, compiler, baseline, orc, w, e):
    inputs = dict(data_in=w)
    outputs = dict(zero_ext=w+e, sign_ext=w+e)
    rows = [(word, "0"*e+word+word[0]*e+word) for word in words(w)]
    known = [(dict(data_in=int(bits, 2)), dict(zero_ext=int(expected[:w+e], 2),
              sign_ext=int(expected[w+e:], 2))) for bits, expected in rows if "x" not in bits]
    args = ["-P", f"W={w}", "-P", f"E={e}"]
    cmd = [compiler, "XExtend.xdl", *args]
    (work/"XExtend.xdl").write_bytes(SOURCE.read_bytes())
    signature = json.loads(call(work, *cmd, "--emit", "signature"))
    require(signature == json.loads(call(work, baseline, *cmd[1:], "--emit", "signature")), "signature")
    require({k: p["width"] for k, p in signature["outputs"].items()} == outputs
            and signature["inputs"]["data_in"]["width"] == w and not signature["domains"], "interface")
    engines(work, cmd, orc, known)
    pins = [(dict(clk=0, rst=0, mask=int("".join("1" if b == "x" else "0" for b in bits), 2),
                  payload=int(bits.replace("x", "0"), 2)), None) for bits, _ in rows]
    observed = interpreter(work, [compiler, HERE/"Cold.xdl", "--library-root", STD, *args], outputs, pins)
    for (bits, expected), got in zip(rows, observed, strict=True):
        require(got["zero_ext"]+got["sign_ext"] == expected, (w, e, bits, got))
    cost = replay(work, cmd, inputs, outputs, "XExtend", rows)
    require(all(not any(x.values()) for x in cost.values()), cost)
    return dict(signature=fingerprint(signature), known=len(known), total=len(rows),
                expected=fingerprint(rows), cost=cost)


def enlarged():
    for hi, lo, tick in product((0, 1, 32767, 32768, 32769, 65534, 65535),
                                (0, 1, 32767, 32768, 65535), (0, 1, 32768, 500000, 524287)):
        delta = hi if hi < 32768 else hi-65536
        first = (tick+delta) % 524288
        yield dict(descriptor=hi*65536+lo, trigger_tick=tick), dict(
            offset_ticks=delta % 524288, width_ticks=lo, open_tick=first,
            close_tick=(first+lo) % 524288, enabled=int(lo != 0))


def pack(widths, row):
    return "".join(format(row[name], f"0{width}b") for name, width in widths.items())


def window(work, compiler, orc, large):
    rows = list(enlarged() if large else oracle.vectors())
    inputs = dict(descriptor=32, trigger_tick=19) if large else oracle.INPUTS
    outputs = {k: 19 if v == 11 else v for k, v in oracle.OUTPUTS.items()} if large else oracle.OUTPUTS
    packed = [(pack(inputs, a), pack(outputs, b)) for a, b in rows]
    files = ("modified/explicit.xdl", "modified/grouped.xdl") if large else (
        "holdout/PulseWindow.xdl", "grouped/PulseWindow.xdl")
    costs = []
    top = work/"PulseWindow.xdl"
    for index, file in enumerate(files):
        top.write_bytes((HERE/file).read_bytes())
        cmd = [compiler, top.name]
        if index:
            cmd += ["--library-root", STD]
            mapping = json.loads(call(work, *cmd, "--emit", "netmap"))
            expected = "std$numeric$$XExtend$W$"+("16" if large else "8")+"$E$3"
            require(mapping["paths"] == {"PulseWindow": "PulseWindow", "PulseWindow.delta": expected,
                    "PulseWindow.count": expected}, "wrong instances")
        engines(work, cmd, orc, rows)
        costs.append(replay(work, cmd, inputs, outputs, "PulseWindow", packed))
    require(costs[0] == costs[1], costs)
    top.write_text(top.read_text().replace("delta.sign_ext", "delta.zero_ext"))
    first = next(i for i, (_, b) in enumerate(rows, 1) if b["offset_ticks"] >= (1 << (outputs["offset_ticks"]-1)))
    engines(work, cmd, orc, [rows[first-1]], "E_MISMATCH")
    return dict(samples=len(rows), vectors=fingerprint(rows), cost=costs, wrong_sign_vector=first,
                sources={f:digest(HERE/f) for f in files})
