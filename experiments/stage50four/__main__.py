"""Observe X propagation at the multiplier inputs and each hardware output."""
import argparse
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..rtl_map.audit import require
from ..stage6a.oracle import _check
from ..stage7a.runner import check_ports, invoke, success
from ..stage7d.measure import digest, version
from ..syntax.verify_rtl import run, write_dut, yosys_read
from . import behavioral, boundary_pairs, classify, consensus, fingerprint, pairs

HERE = Path(__file__).resolve().parent
PRODUCTS = HERE.parent / "stage50hw" / "Products.xum"
SOURCES = (PRODUCTS, HERE/"Inject.xum", HERE/"bench.sv")
FORMATS = ("sv", "v", "rtlil", "gates")


def encoded(bits):
    return dict(value=int(bits.replace("x", "0"), 2),
                known=int("".join("0" if c == "x" else "1" for c in bits), 2))


def event(a, b):
    def mask(bits):
        return int("".join("1" if c == "x" else "0" for c in bits), 2)
    return dict(inputs=dict(clk=0, rst=0, enable=0, mask_a=mask(a), mask_b=mask(b),
                            left=encoded(a)["value"], right=encoded(b)["value"]))


def interpreter(work, exe, params, inputs, references):
    (work/"events.jsonl").write_text("".join(json.dumps(event(*row))+"\n" for row in inputs))
    cmd = [exe, "Inject.xum", "--lib", "Products.xum", *params]
    text = success(invoke(work, cmd, "--events", "events.jsonl", "--known-bits"))
    *rows, end = text.splitlines()
    _check(end, dict(status="ok", engine="interpreter", checked=0, events=len(inputs)), "end")
    for n, (raw, (a, b), (u, s)) in enumerate(zip(rows, inputs, references, strict=True), 1):
        after = dict(seen_a=encoded(a), seen_b=encoded(b), unsigned_full=encoded(u), signed_full=encoded(s))
        _check(raw, dict(event=n, after=after), f"event {n} {a} {b}")
    return digest(work/"events.jsonl")


def observation(inputs, exact, rows):
    stats = classify(inputs, exact, rows)
    n = inputs.index(("x"*len(inputs[0][0]), "0"*len(inputs[0][1])))
    return dict(outputs=fingerprint(rows), x_times_zero=list(rows[n]), **stats)


def hardware(work, a, b, fmt, text, inputs, exact):
    if fmt in ("sv", "v"):
        write_dut(work, text, fmt)
        emitted = original = "dut."+fmt
        read = yosys_read(fmt)+"; proc"
    else:
        emitted, original = "dut.il", "raw.v"
        (work/emitted).write_text(text)
        read = "read_rtlil dut.il"
    run(work, "yosys", "-q", "-p",
        f"{read}; hierarchy -check -top Products; check -assert; write_json raw.json; "
        "write_verilog -noattr raw.v; synth -flatten -noabc -top Products; check -assert; "
        "scc -expect 0; write_json mapped.json; write_verilog -noattr mapped.v")
    results = dict(source=digest(work/emitted))
    for phase, source in [("raw", original), ("mapped", "mapped.v")]:
        module = json.loads((work/(phase+".json")).read_bytes())["modules"]["Products"]
        check_ports(module, dict(a=a, b=b), dict(unsigned_full=a+b, signed_full=a+b))
        cells = Counter(cell["type"] for cell in module["cells"].values())
        expected = 2 if phase == "raw" and fmt != "gates" else 0
        require(cells["$mul"] == expected, f"{phase} {fmt} multipliers: {cells}")
        run(work, "iverilog", "-g2012", "-s", "tb", f"-Ptb.A={a}", f"-Ptb.B={b}",
            "-o", "sim", source, "bench.sv")
        trace = run(work, "vvp", "sim")
        samples = []
        for n, (want, raw) in enumerate(zip(inputs, trace.splitlines(), strict=True), 1):
            x, y, u, s = raw.split()
            require((x, y) == want, f"{phase} {fmt} wrong inputs at {n}: {raw}")
            samples.append((u, s))
        row = observation(inputs, exact, samples)
        if expected:
            require(all(row[k]["behavior_differences"] == 0 for k in ("unsigned", "signed")),
                    f"raw multiplier changed semantics: {fmt} {row}")
        results[phase] = dict(cells=cells, simulated=digest(work/source), **row)
    return results


def experiment(exe, a, b, *, prefix):
    params = ["-P", f"A={a}", "-P", f"B={b}"]
    inputs = boundary_pairs(a, b) if prefix else list(pairs(a, b))
    exact = [consensus(*row) for row in inputs]
    reference = [behavioral(row, full) for row, full in zip(inputs, exact, strict=True)]
    with TemporaryDirectory(prefix="xumi-full-product-") as folder:
        work = Path(folder)
        for path in SOURCES:
            (work/path.name).write_bytes(path.read_bytes())
        (work/"pairs.txt").write_text("".join(f"{x} {y}\n" for x, y in inputs))
        events = interpreter(work, exe, params, inputs, reference)
        outputs = {}
        for fmt in FORMATS:
            text = success(invoke(work, [exe, "Products.xum", *params], "--emit", fmt))
            outputs[fmt] = hardware(work, a, b, fmt, text, inputs, exact)
        return dict(inputs=fingerprint(inputs), events=events, rows=len(inputs),
                    consensus=observation(inputs, exact, exact),
                    interpreter=observation(inputs, exact, reference), hardware=outputs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--json", type=Path)
    parser.add_argument("--compare", action="store_true")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--original", action="store_true", help="compare with the first gate network")
    group.add_argument("--prefix", action="store_true", help="exercise the 16/17 carry boundary")
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    data = dict(compiler=digest(exe), tools=dict(iverilog=version("iverilog", "-V"),
                yosys=version("yosys", "-V"), vvp=version("vvp", "-V")),
                sources={path.name: digest(path) for path in SOURCES}, cases={})
    sizes = ((9, 9), (9, 10)) if args.prefix else ((3, 3), (3, 5))
    for a, b in sizes:
        case = experiment(exe, a, b, prefix=args.prefix)
        data["cases"][f"{a}x{b}"] = case
        print(f"{a}x{b}", case["rows"], "patterns verified")
    require(data["compiler"] == digest(exe), "compiler changed during replay")
    if args.compare:
        archive = "prefix.json" if args.prefix else "results.json" if args.original else "optimized.json"
        saved = json.loads((HERE/archive).read_bytes())
        require(dict(saved, compiler=data["compiler"]) == data, "changed four-state evidence")
        print("Same compiler:", saved["compiler"] == data["compiler"])
    if args.json:
        args.json.write_text(json.dumps(data, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
