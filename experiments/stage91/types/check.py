"""Compare both 1.0.1 executables against independent finite truth tables."""

import argparse
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ...evidence import read_bytes

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ARCHIVE = HERE / "results.json"
FORMATS = ("v", "sv", "rtlil", "gates")


def original(file):
    # Reproducing compiler diagnostics requires the original file names too.
    revision = "ac3731a0f7ba27294e54f940df066fd5a1ce89c999be0686063659a3c4f2b961"
    return read_bytes(revision, "experiments/stage91/types/" + file)


def equal(actual, expected, context):
    if actual != expected:
        raise ValueError(f"{context}: {actual!r} != {expected!r}")


def run(work, *cmd, stdin="", status=0):
    result = subprocess.run(cmd, input=stdin, text=True, capture_output=True, cwd=work, timeout=30)
    equal(result.returncode, status, (cmd, result.stderr[:750], result.stdout[:300]))
    return result.stdout


def identity(exe, reference):
    equal(run(ROOT, exe, "--version").strip(), "xdl 1.0.1", exe)
    digest = sha256(exe.read_bytes()).hexdigest()
    equal(digest, reference, exe)
    return digest


def signed(x, width):
    return x - (1 << width) if x >> (width - 1) else x


def words(w):
    for a, b, k in product(range(1 << w), range(4), range(8)):
        inc = int(b >= 2)
        raw = (signed(a, w) * signed(b, 2)) % (1 << (w + 2))
        expected = dict(full=a * b, signed_full=raw, above_zero=int(raw != 0),
                        plus=a + inc, delta=(a - inc) % (1 << w),
                        selected=int(bool(a & (1 << k))),
                        asr=(signed(a, w) >> k) % (1 << w), lsl=(a << k) % (1 << w))
        yield dict(inputs=dict(a=a, b=b, k=k), expect=expected)


def folds(n):
    for data, mode in product(range(1 << n), range(4)):
        op = 2 if n == 1 else mode
        last = [data.bit_count() % 2, int(data != 0), data % 2, data % 2][op]
        code = op * 4 + int(op < 3) * 2 + last
        yield dict(inputs=dict(data=data, mode=mode),
                   expect=dict(code=code, last=last, valid=int(mode < 3)))


def circuit(top, n):
    if top == "WordOps":
        inputs = dict(a=n, b=2, k=3)
        outputs = dict(full=n+2, signed_full=n+2, plus=n+1, delta=n,
                       selected=1, above_zero=1, asr=n, lsl=n)
        return "W", inputs, outputs, list(words(n))
    return "N", dict(data=n, mode=2), dict(code=4, last=1, valid=1), list(folds(n))


def bits(values, widths):
    return "".join(format(values[port], f"0{w}b") for port, w in widths.items())


def testbench(top, inputs, outputs):
    declarations = [
        f"{kind} [{w-1}:0] {port};" for kind, group in (("reg", inputs), ("wire", outputs))
        for port, w in group.items()
    ]
    wires = ", ".join(f".{name}({name})" for name in inputs | outputs)
    return f"""module tb;
    {' '.join(declarations)}
    {top} dut({wires});
    integer i;
    initial for(i=0; i<{1 << sum(inputs.values())}; i=i+1) begin
      {{{','.join(inputs)}}} = i;
      #1 $display("%b %b", {{{','.join(inputs)}}}, {{{','.join(outputs)}}});
    end
endmodule
"""


def replay(work, source, standard, expected):
    run(work, "iverilog", "-g"+standard, "-s", "tb", "-o", "a.vvp", source, "tb.v")
    rows = run(work, "vvp", "a.vvp").splitlines()
    equal(len(rows), len(expected), source)
    for i, (observed, wanted) in enumerate(zip(rows, expected)):
        equal(observed, wanted, (source, i))


def check_point(work, exe, top, n):
    param, inputs, outputs, rows = circuit(top, n)
    name = top + ".xdl"
    (work / name).write_bytes(original(name))
    cli = [exe, name, "-P", f"{param}={n}"]
    signature = json.loads(run(work, *cli, "--emit", "signature"))
    equal(signature["parameters"], {param: n}, top)
    for side, widths in (("inputs", inputs), ("outputs", outputs)):
        equal({k: v["width"] for k, v in signature[side].items()}, widths, side)
    if top == "Fold":
        equal(signature["inputs"]["mode"]["layout"],
              dict(name="Mode", variants=["Xor", "Or", "Keep"], width=2), top)
    stimuli = "".join(json.dumps(row) + "\n" for row in rows)
    trace = run(work, *cli, "--sim", "-", stdin=stimuli).splitlines()
    count = len(rows)
    equal(len(trace), count + 1, top)
    equal(json.loads(trace[-1]), dict(checked=count, samples=count, engine="interpreter", status="ok"), top)
    for i, row in enumerate(rows):
        equal(json.loads(trace[i]), dict(after=row["expect"], before=None, sample=i+1), (name, row))

    (work / "tb.v").write_text(testbench(top, inputs, outputs))
    expected = [bits(row["inputs"], inputs) + " " + bits(row["expect"], outputs) for row in rows]
    hashes = {}
    for fmt in FORMATS:
        source = "dut." + fmt
        artifact = run(work, *cli, "--emit", fmt)
        hashes[fmt] = sha256(artifact.encode()).hexdigest()
        (work / source).write_text(artifact)
        reader = "read_rtlil"
        if fmt in ("v", "sv"):
            replay(work, source, "2005" if fmt == "v" else "2012", expected)
            reader = "read_verilog" + (" -sv" if fmt == "sv" else "")
        net = f"synth -top {top}; check -assert; write_verilog -noattr net.v"
        run(work, "yosys", "-q", "-p", f"{reader} {source}; {net}")
        replay(work, "net.v", "2005", expected)
    return dict(parameters={param: n}, vectors=count, outputs=hashes,
                table=sha256("\n".join(expected).encode()).hexdigest())


def edits():
    bit = "bit_at(shr(a, k), 0)"
    width = "let incv: uint[W]"
    fn = "fn ident(x: uint[W]) -> uint[W] { return x }\n    let incv: uint[ident(W)]"
    for name, old, new, code, token in (
        ("dynamic_bit", bit, "bit_at(a, k)", "E_CONST", "k"),
        ("dynamic_slice", bit, "bit_at(slice(a, k, k), 0)", "E_CONST", "k"),
        ("past_end", bit, "bit_at(a, W)", "E_RANGE", "bit_at"),
        ("bit_vector", "selected: bit", "selected: uint[1]", "E_TYPE", "bit_at"),
        ("carry", "plus: uint[W + 1]", "plus: uint[W]", "E_TYPE", "+&"),
        ("no_width", "bit_at(b, 1) ? 1 : 0", "1 +% 1", "E_TYPE", "+%"),
        ("raw_multiplier", "smul(a, b)", "smul(a, 2)", "E_TYPE", "2"),
        ("static_product", "umul(a, b)", "a * b", "E_CONST", "a"),
        ("signed_type", "a: uint[W]", "a: sint[W]", "E_SYNTAX", "sint"),
        ("remainder", width, "let incv: uint[exact_div(W, 2)]", "E_DIV", "exact_div"),
        ("function_width", width, fn, "E_CONST", "ident"),
    ):
        yield name, "WordOps", {}, old, new, code, token
    yield "zero_param", "WordOps", {"W": 0}, "", "", "E_PARAM", "W"
    yield "constraint", "WordOps", {"W": 6}, "", "", "E_CONSTRAINT", "where"

    call = "update(bit_at(data, 0), bit_at(data, 0), mode)"
    bound = f"let probe = {call}\n    drive valid = probe.valid"
    loop = "for i in N {"
    prev = "items[i - 1]"
    skip = "for j in 0 { let ignored[j] = missing }\n    " + loop
    for name, params, old, new, code, token in (
        ("direct_field", {}, bound, f"drive valid = {call}.valid", "E_SYNTAX", "."),
        ("enum_literal", {}, "Mode.Keep", "2", "E_TYPE", "2"),
        ("packed_pair", {}, "return Pair(value = z, valid = enum_valid(op))",
         "return pack(Pair(value = z, valid = enum_valid(op)))", "E_TYPE", "pack"),
        ("capture_unused", {}, "fn update(", "fn unused(x: bit) -> bit { return mode }\n    fn update(",
         "E_NAME", "mode"),
        ("recursion", {}, "let z =", "let sub = update(x, y, op)\n        let z =",
         "E_RECURSION", "update"),
        ("dynamic_index", {}, "items[N - 1].pair", "items[data].pair", "E_CONST", "data"),
        ("dynamic_count", {}, loop, "for i in data {", "E_CONST", "data"),
        ("skipped", {"N": 1}, prev, "items[i - 2]", None, None),
        ("selected", {"N": 2}, prev, "items[i - 2]", "E_CONST", "-"),
        ("unparsed", {"N": 1}, prev, "items[]", "E_SYNTAX", "]"),
        ("zero_trip", {}, loop, skip, None, None),
        ("one_trip", {}, loop, skip.replace("in 0", "in 1"), "E_NAME", "missing"),
    ):
        yield name, "Fold", params, old, new, code, token


def check_edits(work, exe):
    result = {}
    for name, top, params, old, new, code, token in edits():
        file = top + ".xdl"
        source = original(file).decode()
        if old and old not in source:
            raise ValueError(name)
        source = source.replace(old, new, 1)
        (work / file).write_text(source)
        request = json.dumps(dict(version=1, top=file, params=params)) + "\n"
        reply = json.loads(run(work, exe, "--session-v1", stdin=request, status=int(code is not None)))
        equal(reply["ok"], code is None, name)
        if code is None:
            result[name] = {"ok": True}
            continue
        diag = reply["diagnostic"]
        pos = diag["primary"]
        equal(diag["code"], code, name)
        equal(pos["file"], file, name)
        line = source.splitlines()[pos["line"] - 1]
        equal(line[pos["column"]-1:pos["end_column"]-1], token, name)
        result[name] = dict(code=code, message=diag["message"], token=token,
                            at=f"{file}:{pos['line']}:{pos['column']}")
    return result


def measure():
    release = json.loads((ROOT / "experiments/patch_release/build.json").read_text())
    matrix = json.loads((ROOT / "experiments/patch_matrix/results.json").read_text())
    versions = dict(yosys=run(ROOT, "yosys", "-V").strip(),
                    iverilog=run(ROOT, "iverilog", "-V").splitlines()[0].strip())
    ids = {}
    results = {}
    for name, path, digest in (
        ("published", "target/v101/revised/published-download/kit/xdl", release["package"]["compiler"]),
        ("default", "target/v101/revised/matrix/default/release/xdl", matrix["hashes"]["default"]),
    ):
        exe = ROOT / path
        ids[name] = identity(exe, digest)
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            points = {top: [check_point(work, exe, top, n) for n in (1, 3, 5)]
                      for top in ("WordOps", "Fold")}
            results[name] = dict(points=points, edits=check_edits(work, exe))
    equal(results["published"], results["default"], "distributions")
    return dict(compilers=ids, tools=versions, **results["published"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--print", action="store_true", help="write fresh measurements to stdout")
    args = parser.parse_args()
    report = measure()
    if args.print:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        equal(report, json.loads(ARCHIVE.read_text()), "archive")
        count = sum(point["vectors"] for cases in report["points"].values() for point in cases)
        failed = sum("code" in edit for edit in report["edits"].values())
        print(f"Each 1.0.1 binary: {count} vectors x 7 paths, {failed} rejections, "
              f"{len(report['edits']) - failed} accepted controls. Archive matched.")


if __name__ == "__main__":
    main()
