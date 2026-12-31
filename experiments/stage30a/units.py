"""Check arbitrary signed data times an 8-bit signed coefficient."""

from itertools import product
import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from ..stage7a.runner import check_ports, invoke, success
from ..syntax.verify_rtl import check_language, run
from .circuits import DOUBLE, MUL, WIRED
from .net import TARGETS, start, summary, synth

WIDTHS = (1, 2, 4, 8, 12, 19, 65)


def patterns(w):
    rng = Random(30 + w)
    if w <= 4:
        pairs = product(range(1 << w), range(256))
    else:
        edges = (0, 1, (1 << w)-1, 1 << (w-1), (1 << (w-1))-1)
        pairs = [*product(edges, (0, 1, 127, 128, 255)), *((rng.getrandbits(w), b) for b in range(256))]
    known, answers = [], []
    for a, b in pairs:
        x = a - (1 << w) if a >= (1 << (w-1)) else a
        y = b - 256 if b >= 128 else b
        known.append(f"{a:0{w}b}{b:08b}")
        answers.append(format((x*y) % (1 << (w+8)), f"0{w+8}b"))
    partial = []
    for bit in range(w+8):
        for symbol in ("x", "z"):
            for value in (0, (1 << (w+8))-1, rng.getrandbits(w+8)):
                text = format(value, f"0{w+8}b")
                partial.append(text[:bit]+symbol+text[bit+1:])
    return known, answers, partial


def replay(work, file, w, vectors, answers):
    tb = f"""module tb;
        reg [{w+7}:0] data [0:{len(vectors)-1}];
        reg [{w-1}:0] a;
        reg [7:0] b;
        wire [{w+7}:0] product;
        integer i;
        Mul8 dut(.a(a), .b(b), .product(product));
        initial begin
            $readmemb("pins.bin", data);
            for (i=0; i<{len(vectors)}; i=i+1) begin
                {{a,b}}=data[i]; #1; $display("%b", product);
            end
        end
    endmodule"""
    (work / "tb.v").write_text(tb)
    (work / "pins.bin").write_text("\n".join(vectors) + "\n")
    language = "-g2012" if file.endswith(".sv") else "-g2001"
    run(work, "iverilog", language, "-s", "tb", "-o", "sim", file, "tb.v", timeout=90)
    output = run(work, "vvp", "sim", timeout=120).splitlines()
    if len(output) != len(vectors) or any(len(s) != w+8 or set(s)-set("01xz") for s in output):
        raise ValueError(f"incomplete or malformed trace {file}")
    for i, answer in enumerate(answers):
        if output[i] != answer:
            raise ValueError(f"width {w}, {file}, {vectors[i]}: {output[i]} != {answer}")
    return output[len(answers):]


def masked(work, compiler, w, vectors, original):
    # Top-level input pins require integers. Mask a never-clocked register instead.
    params = "" if original else f"[W = {w}]"
    (work / "Probe.xum").write_text(f"""module Probe(
        in clk: clock, in rst: bit, in mask: uint[{w+8}], in data: uint[{w+8}],
        out product: uint[{w+8}]) {{
        sync rising(clk) reset high(rst) {{
            reg initial_value: uint[{w+8}] = 0
            let val = (initial_value & mask) | data
            inst m = Mul8{params}(a = slice(val, {w+7}, 8), b = slice(val, 7, 0))
            next initial_value = data
            drive product = m.product
        }}
    }}""")
    rows = []
    for text in vectors:
        data = int(text.replace("x", "0").replace("z", "0"), 2)
        mask = 1 << next(i for i, c in enumerate(reversed(text)) if c in "xz")
        rows.append(json.dumps(dict(inputs=dict(clk=0, rst=0, data=data, mask=mask))))
    (work / "trace.jsonl").write_text("\n".join(rows)+"\n")
    result = success(invoke(work, [compiler, "Probe.xum", "--lib", "Mul8.xum",
                                   "--events", "trace.jsonl", "--known-bits"]))
    lines = [json.loads(line) for line in result.splitlines()]
    if lines.pop() != dict(status="ok", events=len(rows), checked=0, engine="interpreter"):
        raise ValueError("incomplete interpreter trace")
    words = []
    for row in lines:
        field = row["after"]["product"]
        words.append("".join(str((field["value"] >> i) & 1) if (field["known"] >> i) & 1 else "x"
                             for i in reversed(range(w+8))))
    return words


def completions(text, w):
    """Every definite output bit must be sound for both completions."""
    choices = []
    for c in "01":
        bits = text.replace("x", c).replace("z", c)
        a = int(bits[:-8], 2) - ((1 << w) if bits[0] == "1" else 0)
        b = int(bits[-8:], 2) - (256 if bits[-8] == "1" else 0)
        choices.append(format(a*b % (1 << (w+8)), f"0{w+8}b"))
    return choices


def prove(work):
    # Corresponding named wires are checked too. Do not treat a timeout as success.
    script = ("read_verilog -sv double.sv; rename Mul8 gold; read_verilog -sv wired.sv; "
              "rename Mul8 candidate; equiv_make gold candidate compare; hierarchy -check -top compare; "
              "equiv_simple -short; equiv_status -assert")
    text = run(work, "yosys", "-Q", "-p", script, timeout=90)
    if "Equivalence successfully proven!" not in text:
        raise ValueError("unproved multiplier")
    return next(line.strip() for line in text.splitlines() if "are proven and 0 are unproven" in line)


def unit(compiler, w, t):
    known, answers, partial = patterns(w)
    result = dict(known=len(known), partial=len(partial))
    traces = {}
    with TemporaryDirectory(prefix="mul-") as tmp:
        work = Path(tmp)
        for key, source in (("double", MUL if w == 8 else DOUBLE), ("wired", WIRED)):
            (work / "Mul8.xum").write_text(source)
            cmd = [compiler, "Mul8.xum", "--emit", t]
            if source != MUL:
                cmd += ["-P", f"W={w}"]
            file = "dut." + (t if t in ("sv", "v") else "il")
            code = success(invoke(work, cmd))
            (work / file).write_text(code)
            if t == "sv":
                (work / f"{key}.sv").write_text(code)
            model = synth(work, t, "Mul8")
            result[key] = summary(model)
            check_ports(model, dict(a=w, b=8), dict(product=w+8))
            if result[key]["flops"]:
                raise ValueError("unexpected multiplier state")
            if t in ("sv", "v"):
                check_language(work, t)
            else:
                run(work, "yosys", "-q", "-p", start(t, "Mul8") + "write_verilog -noattr raw.v")
                check_language(work, "v", "raw")
                file = "raw.v"
            check_language(work, "v", "mapped")
            traces[key] = {label: replay(work, path, w, known+partial, answers)
                           for label, path in (("raw", file), ("mapped", "mapped.v"))}
            if t == "sv":
                traces[key]["interpreter"] = masked(work, compiler, w, partial, source == MUL)
        if t == "sv":
            result["proof"] = prove(work)
    result["differences"] = {}
    for phase in traces["double"]:
        for idx, text in enumerate(partial):
            for answer in completions(text, w):
                for key in traces:
                    value = traces[key][phase][idx]
                    if any(a in "01" and a != b for a, b in zip(value, answer, strict=True)):
                        raise ValueError(f"{phase}, {key}: unsound bit in {text} -> {value}")
        changes = [(bits, a, b) for bits, a, b in zip(partial, traces["double"][phase],
                                                        traces["wired"][phase], strict=True) if a != b]
        result["differences"][phase] = dict(count=len(changes), first=changes[0] if changes else None)
    return result


def compare_units(compiler, workers):
    cases = list(product(WIDTHS, TARGETS))
    records = {str(w): {} for w in WIDTHS}
    for (w, t), result in zip(cases, workers.map(lambda p: unit(compiler, *p), cases), strict=True):
        records[str(w)][t] = result
        if t == "gates":
            print("unit", w, flush=True)
    return records
