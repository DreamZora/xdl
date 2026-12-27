"""Audit every 3x3 input over {0,1,X}, including conservative loss of known bits."""

import argparse
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .runner import FORMATS, HERE, prepare
from ..rtl_map.audit import require
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest, version
from ..syntax.verify_rtl import run, ROOT

PATTERNS = ["".join(p) for p in product("01x", repeat=6)]
BENCH = """module bench;
    reg [2:0] a, b;
    wire [5:0] u, s;
    reg [5:0] stimulus [0:728];
    integer i;
    Products dut(.a(a), .b(b), .unsigned_full(u), .signed_full(s));
    initial begin
        $readmemb("stimulus.bin", stimulus);
        for (i=0; i<729; i=i+1) begin
            {a,b} = stimulus[i]; #1;
            $display("%b %b%b", {a,b}, u, s);
        end
    end
endmodule
"""


def consensus(bits):
    result = set()
    for p in product(*["01" if d == "x" else d for d in bits]):
        a = int("".join(p[:3]), 2)
        b = int("".join(p[3:]), 2)
        signed = ((a ^ 4)-4)*((b ^ 4)-4)
        result.add(f"{a*b:06b}{signed % 64:06b}")
    return "".join(col[0] if len(set(col)) == 1 else "x" for col in zip(*result))


def losses(expected, traces):
    missing = [0, 0]
    for pins, want, got in zip(PATTERNS, expected, traces, strict=True):
        require(len(got) == 12, "lost output bits")
        for i, (w, g) in enumerate(zip(want, got)):
            if g == "x":
                missing[i//6] += int(w != "x")
            else:
                require(w == g, f"{pins}: unsound bit {i} in {got}, consensus {want}")
    return missing


def measure(work, cmd, target, expected):
    source = success(invoke(work, cmd, "--emit", target))
    (work/"source").write_text(source)
    direct = target in ("rtlil", "gates")
    read = "read_rtlil source" if direct else "read_verilog -sv source; proc"
    run(work, "yosys", "-q", "-p",
        f"{read}; hierarchy -check -top Products; check -assert; write_verilog -noattr raw.v; "
        "synth -top Products -flatten -noabc; check -assert; write_verilog -noattr mapped.v")
    traces = []
    for path in ("raw.v" if direct else "source", "mapped.v"):
        run(work, "iverilog", "-g2012", "-s", "bench", "-o", "sim", path, "tb.sv")
        rows = run(work, "vvp", "sim").splitlines()
        inputs, outputs = zip(*(row.split() for row in rows), strict=True)
        require(list(inputs) == PATTERNS, "input drift")
        traces.append(outputs)
    raw, mapped = traces
    changes = [dict(inputs=pins, raw=x, mapped=y, consensus=w)
               for pins, x, y, w in zip(PATTERNS, raw, mapped, expected) if x != y]
    return dict(raw_lost=losses(expected, raw), mapped_lost=losses(expected, mapped),
                changed=len(changes), first=changes[:1], source=digest(work/"source"),
                traces=[sha256("".join(rows).encode()).hexdigest() for rows in traces])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xdl"))
    cli.add_argument("--compare", action="store_true")
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    exe = args.compiler.resolve(strict=True)
    expected = [consensus(bits) for bits in PATTERNS]
    with TemporaryDirectory(prefix="xdl-product-x-") as tmp:
        work = Path(tmp)
        cmd, paths = prepare(work, exe, "Products")
        cmd += ["-P", "A=3", "-P", "B=3"]
        (work/"tb.sv").write_text(BENCH)
        (work/"stimulus.bin").write_text("\n".join(PATTERNS)+"\n")
        results = {fmt: measure(work, cmd, fmt, expected) for fmt in FORMATS}
        files = {str(p): digest(work/p) for p in paths}
    report = dict(formats=results, compiler=digest(exe), files=files, samples=len(expected),
                  yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"))
    text = json.dumps(report, indent=2, sort_keys=True)+"\n"
    for fmt, info in results.items():
        print(fmt, info["raw_lost"], info["mapped_lost"], info["changed"], info["first"])
    if args.compare:
        require((ROOT/HERE/"ternary.json").read_text() == text, "different ternary report")
    if args.json:
        if args.json.resolve() in {exe, *(ROOT/p for p in files)}:
            cli.error("use a separate report path")
        args.json.write_text(text)


if __name__ == "__main__":
    main()
