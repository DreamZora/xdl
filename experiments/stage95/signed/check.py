"""Independent signed truth tables and the public stage-94 MAC contract."""
import argparse
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report
from experiments.stage91.types.check import equal, bits, run, signed, words
from experiments.stage94 import check as shared
from experiments.stage94.spec import MAC, cases, ports

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BASE = ROOT / "target/stage94/xumi/target/release/xdl"
PROBE = ROOT / "target/stage95signed/probe/target/release/xdl"
MEASURE = ROOT / "docs/measurements/stage-95/signed"
FORMATS = {"v": ".v", "sv": ".sv", "rtlil": ".il", "gates": ".gates.il"}
ARMS = ("plain", "library", "typed")


def cli(arm, top, params):
    path = HERE / arm / (top + ".xum")
    if top == "Trial" and arm == "plain":
        path = ROOT / "experiments/stage94/xumi/mac.xum"
    if top == "Quantize":
        path = HERE / "Quantize.xum"
    cmd = [PROBE if arm == "typed" else BASE, path]
    if top == "Control":
        child = "typed" if arm == "typed" else "plain"
        cmd += ["--lib", HERE / child / "multiply.xum"]
    if arm == "library":
        cmd += ["--library-root", ROOT / "stdlib"]
        if top == "Control":
            cmd += ["--library-root", ROOT / "experiments/stage97/components/lib"]
    for param, value in params.items():
        cmd += ["-P", f"{param}={value}"]
    return cmd


def control(w):
    inputs = dict(value=w, limit=w, gain=2, shift=8)
    outputs = dict(below=1, above=1, last_negative=1, product=w+2, sum=w+1,
                   wrapped=w, asr=w, clipped_bits=w)
    bound = 1 << (w-1)
    if w <= 3:
        values = range(-bound, bound)
        shifts = range(256)
    else:
        values = [-bound, -bound+1, -1, 0, 1, bound-2, bound-1]
        shifts = sorted({0, 1, w-1, w, w+1, 63, 64, 127, 128, 255})
    rows = []
    for x, y, g, k in product(values, values, range(-2, 2), shifts):
        raw = dict(value=x % (2*bound), limit=y % (2*bound), gain=g % 4, shift=k)
        out = dict(below=int(x < y), above=int(x*g > 0), last_negative=int(x == -1),
                   product=(x*g) % (8*bound), sum=(x+y) % (4*bound),
                   wrapped=(x+y) % (2*bound), asr=(x >> k) % (2*bound),
                   clipped_bits=(x*g) % (2*bound))
        rows.append((raw, None, out))
    return inputs, outputs, rows


def quantize(w, f, n):
    outputs = dict(rounded=w-f+1, result=n, inexact=1, overflow=1)
    rows = []
    limit = 1 << (n-1)
    for raw in range(1 << w):
        whole, frac = divmod(signed(raw, w), 1 << f)
        half = 1 << (f-1)
        rounded = whole + int(frac > half or (frac == half and whole % 2 == 1))
        result = min(max(rounded, -limit), limit - 1)
        out = dict(rounded=rounded % (1 << (w-f+1)), result=result % (1 << n),
                   inexact=int(frac != 0), overflow=int(rounded != result))
        rows.append((dict(raw=raw), None, out))
    return dict(raw=w), outputs, rows


def trace(work, cmd, rows):
    raw = "".join(json.dumps({"inputs": inputs}) + "\n" for inputs, _, _ in rows)
    lines = run(work, *cmd, "--sim", "-", "--batch-size", "256", stdin=raw).splitlines()
    equal(json.loads(lines.pop()), dict(checked=0, samples=len(rows), engine="interpreter",
                                        status="ok"), cmd)
    equal(len(lines), len(rows), cmd)
    for i, (line, (_, before, after)) in enumerate(zip(lines, rows), 1):
        reply = json.loads(line)
        equal(reply["sample"], i, cmd)
        if before is not None:
            equal(reply["before"], before, (i, "before", cmd))
        equal(reply["after"], after, (i, "after", cmd))


def bench(work, top, inputs, outputs, rows):
    width = sum(inputs.values()) + sum(outputs.values())
    with (work / "vectors.txt").open("w") as f:
        for ins, _, outs in rows:
            packed = bits(ins, inputs) + bits(outs, outputs)
            equal(len(packed), width, (ins, outs))
            f.write(packed + "\n")
    pins = ", ".join(f".{pin}({pin})" for pin in inputs | outputs)
    wires = [f"{kind} [{w-1}:0] {pin};" for kind, group in (("reg", inputs), ("wire", outputs))
             for pin, w in group.items()]
    (work / "tb.v").write_text(f"""module testbench;
    reg [{width-1}:0] rows [0:{len(rows)-1}];
    reg [{sum(outputs.values())-1}:0] expected;
    integer i;
    {' '.join(wires)}
    {top} uut({pins});
    initial begin
        $readmemb("vectors.txt", rows);
        for(i = 0; i < {len(rows)}; i = i+1) begin
            {{{','.join(inputs)}, expected}} = rows[i];
            #1;
            if ({{{','.join(outputs)}}} !== expected) begin
                $display("row %d got %b expected %b",i,{{{','.join(outputs)}}},expected);
                $finish;
            end
        end
        $display("pass {len(rows)}");
    end
endmodule
""")


def replay(work, design, count, mode="2005"):
    run(work, "iverilog", "-g"+mode, "-s", "testbench", "-o", "sim", design, "tb.v")
    equal(run(work, "vvp", "sim").splitlines()[0], f"pass {count}", design)


def combinational(work, top, fmt, design, count):
    reader = "read_rtlil"
    if fmt in ("v", "sv"):
        reader = "read_verilog" + (" -sv" if fmt == "sv" else "")
        mode = "2005" if fmt == "v" else "2012"
        run(work, "iverilog", "-g"+mode, "-s", top, "-tnull", design)
        replay(work, design, count, mode)
    run(work, "yosys", "-q", "-p", f"{reader} {design}; synth -top {top} -flatten -noabc; "
        "check -assert; scc -expect 0; write_json net.json; write_verilog -noattr net.v")
    replay(work, "net.v", count)
    modules = json.loads((work / "net.json").read_text())["modules"]
    cells = shared.leaves(modules, top)
    cells.pop("$scopeinfo", None)
    equal([k for k in cells if "DFF" in k or "LATCH" in k], [], top)
    return dict(cells=sum(cells.values()), flops=0)


def verify(top, params, data, arms, key=None):
    inputs, outputs, rows = data
    print(top, params, len(rows), flush=True)
    results = {}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        if key is None:
            bench(work, top, inputs, outputs, rows)
        for arm in arms:
            cmd = cli(arm, top, params)
            signature = json.loads(run(work, *cmd, "--emit", "signature"))
            for direction, pins in (("inputs", inputs), ("outputs", outputs)):
                actual = signature[direction]
                equal({k: v["width"] for k, v in actual.items()}, pins, (arm, direction))
                for name, width in pins.items():
                    if name in {"value", "limit", "gain", "product", "sum", "wrapped", "asr",
                                "xa", "xb", "bias", "dout"}:
                        typ = "sint" if arm == "typed" else "uint"
                        equal(actual[name]["type"], f"{typ}[{width}]", name)
            trace(work, cmd, rows)
            area = {}
            for fmt, suffix in FORMATS.items():
                path = work / ("design" + suffix)
                path.write_text(run(work, *cmd, "--emit", fmt))
                if key is None:
                    area[fmt] = combinational(work, top, fmt, path.name, len(rows))
                else:
                    net = shared.check(work, path, key, synth=True)
                    equal(net["flops"], (params["W"] + 3) * params["L"], (key, fmt))
                    area[fmt] = dict(cells=net["cells"], flops=net["flops"])
            results[arm] = area
    return dict(params=params, vectors=len(rows), area=results)


def legacy():
    # The old unsigned interpretation must be unchanged; compare artifacts byte for byte.
    source = ROOT / "experiments/stage91/types/WordOps.xum"
    result = {}
    for w in (1, 3, 5):
        rows = [(r["inputs"], None, r["expect"]) for r in words(w)]
        args = [source, "-P", f"W={w}"]
        for exe in BASE, PROBE:
            trace(ROOT, [exe, *args], rows)
        for fmt in (*FORMATS, "signature", "map"):
            request = [*args, "--emit", fmt]
            equal(run(ROOT, PROBE, *request), run(ROOT, BASE, *request), (w, fmt))
        result[w] = dict(vectors=len(rows), negative=sum(
            signed(o["signed_full"], w+2) < 0 for _, _, o in rows))
    return result


def measure():
    return dict(legacy=legacy(),
                control=[verify("Control", {"W": w}, control(w), ARMS)
                         for w in (1, 3, 17, 65, 129)],
                mac={key: verify("Trial", dict(zip("WSL", p)), (*ports(key), list(cases(key))),
                                 ARMS, key) for key, p in MAC.items()},
                quantize=[verify("Quantize", dict(zip("WFN", p)), quantize(*p), ("library",))
                          for p in [(2, 1, 1), (10, 3, 4), (10, 3, 8)]])


def save(report, name, output):
    data = json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    if output:
        save_report(output, data)
    else:
        equal(data, (MEASURE / name).read_text(), name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", type=new_report, metavar="NEW_FILE")
    args = parser.parse_args()
    save(measure(), "hardware.json", args.record)
