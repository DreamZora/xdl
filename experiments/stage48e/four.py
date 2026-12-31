"""Exhaustive 0, 1, X controls and data, with independent two-state completions."""
import argparse
from collections import Counter
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..baselines.runner import FORMATS, DIRECT
from ..rtl_map.audit import require
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest
from ..syntax.verify_rtl import ROOT, run, write_dut, yosys_read
from .narrow import reduce_width
from .runner import HERE, LIB


def reference(bits, w, k, n):
    """Binary-only oracle. A fixed output in a ternary run must match each completion."""
    word, distance = int(bits[:w], 2), int(bits[w:w+k], 2)
    if n:
        patch = int(bits[w+k:], 2)
        ok = distance+n <= w
        mask = (1 << n)-1
        field = (word >> distance) & mask if ok else 0
        result = ((word & ~(mask << distance)) | (patch << distance)) if ok else word
        return f"{int(ok)}{field:0{n}b}{result:0{w}b}"
    ok = distance < w
    d = distance if ok else 0
    src = bits[:w]
    return str(int(ok)) + src[d:] + src[:d] + src[-d:] + src[:-d]


def consensus(rows, w, k, n):
    known = {x: reference(x, w, k, n) for x in rows if "x" not in x}
    for x in rows:
        if x not in known:
            values = [known["".join(p)] for p in product(*("01" if b == "x" else b for b in x))]
            known[x] = "".join(col[0] if len(set(col)) == 1 else "x" for col in zip(*values, strict=True))
    return known


def bench(w, k, n, count):
    if n:
        pins = f"""reg [{n-1}:0] patch;
wire [{n-1}:0] extracted;
XWindow dut(.data_in(data_in), .offset(distance), .replacement(patch),
            .valid(valid), .extracted(extracted), .updated(result));"""
    else:
        pins = f"""wire [{w-1}:0] rotated;
XRotate dut(.data_in(data_in), .amount(distance), .valid(valid), .left(rotated), .right(result));"""
    return f"""module tb;
integer i;
reg [{w-1}:0] data_in;
reg [{k-1}:0] distance;
reg [{w+k+n-1}:0] samples [0:{count-1}];
wire valid;
wire [{w-1}:0] result;
{pins}
initial begin
    $readmemb("inputs.bin", samples);
    for (i=0; i<{count}; i=i+1) begin
        {{data_in, distance{', patch' if n else ''}}} = samples[i];
        #1;
        $display("%b", {{valid, {'extracted' if n else 'rotated'}, result}});
    end
    $display("DONE");
    $finish;
end
endmodule
"""


def replay(work, top, target, text, rows, oracle):
    if target in DIRECT:
        (work/"dut.il").write_text(text)
        read = "read_rtlil dut.il"
        raw = "raw.v"
    else:
        write_dut(work, text, target)
        read = yosys_read(target) + "; proc"
        raw = "dut."+target
    run(work, "yosys", "-q", "-p",
        f"{read}; hierarchy -check -top {top}; check -assert; write_verilog -noattr raw.v; "
        f"synth -flatten -noabc -top {top}; check -assert; write_verilog -noattr mapped.v")
    for phase, source in (("raw", raw), ("mapped", "mapped.v")):
        run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", source, "tb.sv")
        output = run(work, "vvp", "sim").splitlines()
        require(output[len(rows)] == "DONE", "missing samples")
        out = output[:len(rows)]
        for pins, actual in zip(rows, out, strict=True):
            expected = oracle[pins]
            require(len(actual) == len(expected) and all(x in "01x" for x in actual), actual)
            if "x" not in pins:
                require(actual == expected, f"binary mismatch {pins}: {actual} vs {expected}")
            require(all(x == "x" or x == y for x, y in zip(actual, expected, strict=True)),
                    f"false certainty {pins}: {actual} vs {expected}")
        yield target+"/"+phase, out


def differences(rows, left, right):
    counts = Counter()
    first = None
    for i, (x, a, b) in enumerate(zip(rows, left, right, strict=True), 1):
        if a != b:
            counts["changed"] += 1
            counts["valid"] += int(a[0] != b[0])
            for s, t in zip(a, b, strict=True):
                if s != t:
                    require("x" in (s, t), "opposite known results")
                    counts["resolved" if s == "x" else "lost"] += 1
            if first is None:
                first = dict(sample=i, inputs=x, baseline=a, candidate=b)
    return dict(changed=counts["changed"], valid=counts["valid"], resolved=counts["resolved"],
                lost=counts["lost"], first=first)


def check(work, compiler, w, k, n):
    top = "XWindow" if n else "XRotate"
    rows = ["".join(p) for p in product("01x", repeat=w+k+n)]
    expected = consensus(rows, w, k, n)
    (work/"inputs.bin").write_text("\n".join(rows)+"\n")
    (work/"tb.sv").write_text(bench(w, k, n, len(rows)))
    file = top+".xum"
    base = (LIB.parent/file).read_text()
    cmd = [compiler, file, "-P", f"W={w}", "-P", f"K={k}"]
    if n:
        cmd += ["-P", f"N={n}"]
    report = dict(count=len(rows), inputs=digest(work/"inputs.bin"), modes={})
    baseline = {}
    for mode in ("baseline", "narrow", "upper"):
        body = base if mode == "baseline" else reduce_width(base, not n, mode == "upper")
        (work/file).write_text(body)
        data = dict(source=digest(work/file), traces={})
        for target in FORMATS:
            text = success(invoke(work, cmd, "--emit", target))
            for key, values in replay(work, top, target, text, rows, expected):
                row = dict(trace=sha256("\n".join(values).encode()).hexdigest())
                if mode == "baseline":
                    baseline[key] = values
                else:
                    row.update(differences(rows, baseline[key], values))
                data["traces"][key] = row
        report["modes"][mode] = data
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT/"target/release/xumi")
    parser.add_argument("--json", type=Path)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    result = dict(compiler=digest(compiler), cases={})
    for w, k, n in ((1, 2, 0), (1, 2, 1), (3, 3, 0), (3, 3, 2)):
        with TemporaryDirectory(prefix="xumi-ternary-") as temp:
            key = f"W{w}_K{k}_N{n}"
            record = check(Path(temp), compiler, w, k, n)
            result["cases"][key] = record
            for mode in ("narrow", "upper"):
                print(key, mode, record["modes"][mode]["traces"]["sv/raw"])
    if args.json:
        args.json.write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")
    if args.compare:
        old = json.loads((HERE/"four.json").read_bytes())
        require(dict(old, compiler=result["compiler"]) == result, "four-state evidence changed")


if __name__ == "__main__":
    main()
