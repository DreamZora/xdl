"""Replay Quant before and after synthesis and prove each result against Spec."""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from . import FAULTS, inputs, quantize
from ...example_history import ROOT
from ...stage5.runner import edit
from ...stage7a.runner import check_ports, invoke, success
from ...stage7d.measure import digest, version
from ...stage8a.small import check_cells
from ...syntax.verify_rtl import check_language, run, write_dut, yosys_read

SOURCE = ROOT / "examples/conv/Quant.xdl"
SPEC = Path(__file__).with_name("Spec.v")
TARGETS = ("sv", "v", "rtlil", "gates")


def diagnostics(work, binary):
    source = SOURCE.read_text()
    errors = {}
    for tag, text, prefix in (
        ("untyped", edit(source, "let zero = wide & 0", "let zero = sign ? 0 : 0"),
         "7:21: E_TYPE:"),
        ("oversize", edit(source, "let zero = wide & 0", "let zero = wide & 17179869184"),
         "7:23: E_RANGE:"),
        ("reserved", source.replace("lane", "channel"), "3:37: E_NAME:"),
    ):
        (work / SOURCE.name).write_text(text)
        p = invoke(work, [binary, SOURCE.name], "--emit", "ir")
        if p.returncode != 1 or p.stdout or not p.stderr.startswith(f"{SOURCE.name}:{prefix}"):
            raise ValueError(f"{tag}: unexpected diagnostic {p.stderr[:300]}")
        errors[tag] = p.stderr.strip()
    return errors


def prepare(work, rows):
    pins = [dict(value=v & 0xffffffff, lane=lane) for v, lane in rows]
    (work / "vectors.jsonl").write_text("".join(json.dumps(dict(inputs=p)) + "\n" for p in pins))
    (work / "inputs.bin").write_text("".join(f"{p['value']:032b}{p['lane']:03b}\n" for p in pins))
    (work / "tb.sv").write_text(f"""
module tb;
    reg [34:0] vector [0:{len(rows)-1}];
    reg [31:0] value;
    reg [2:0] lane;
    wire [7:0] q;
    Quant dut(.value(value), .lane(lane), .q(q));
    integer i;
    initial begin
        $readmemb("inputs.bin", vector);
        for (i = 0; i < {len(rows)}; i = i + 1) begin
            {{value, lane}} = vector[i];
            #1;
            $display("%b", q);
        end
    end
endmodule
""")


def compare(rows, words, fault):
    if len(words) != len(rows):
        raise ValueError(f"expected {len(rows)} observations, got {len(words)}")
    for sample, ((value, lane), bits) in enumerate(zip(rows, words), 1):
        expected = quantize(value, lane)
        if bits != f"{expected & 255:08b}":
            if fault and sample == 2 and bits == f"{FAULTS[fault][-1] & 255:08b}":
                return
            raise ValueError(f"sample {sample}, value={value}, lane={lane}, "
                             f"q={bits}, expected {expected & 255:08b}")
    if fault:
        raise ValueError(f"missed {fault}")


def simulate(work, binary, engine, rows, fault):
    result = success(invoke(work, [binary, SOURCE.name], "--sim", "vectors.jsonl",
                            "--engine", engine, timeout=60))
    frames = [json.loads(line) for line in result.splitlines()]
    summary = frames.pop()
    if summary != dict(engine=engine, checked=0, samples=len(rows), status="ok"):
        raise ValueError(summary)
    words = []
    for index, frame in enumerate(frames, 1):
        q = frame["after"]["q"]
        if type(q) is not int or frame != dict(after=dict(q=q), before=None, sample=index):
            raise ValueError(f"unexpected replay frame {frame}")
        words.append(f"{q:08b}")
    compare(rows, words, fault)


def prove(work, loader, fault):
    # A wrong design must yield a SAT witness, never a tool failure.
    command = (f"{loader}; read_verilog Spec.v; miter -equiv -flatten Spec Quant m; "
               "hierarchy -check -top m; proc; opt; check -assert; "
               "sat -prove trigger 0 -show-inputs m")
    report = run(work, "yosys", "-p", command, timeout=60)
    expected = "model found: FAIL!" if fault else "no model found: SUCCESS!"
    if report.count("SAT proof finished") != 1 or "SAT proof finished - " + expected not in report:
        raise ValueError(f"unexpected SAT result {report[-950:]}")


def cells(work, name, target):
    modules = json.loads((work / name).read_text())["modules"]
    if set(modules) != {"Quant"}:
        raise ValueError(f"unexpected modules {list(modules)}")
    module = modules["Quant"]
    check_ports(module, {"value": 32, "lane": 3}, {"q": 8})
    items = module["cells"].values()
    if any("Q" in c["connections"] or "mem" in c["type"] for c in items):
        raise ValueError("unexpected state in combinational quantizer")
    if target in ("rtlil", "gates"):
        check_cells(target, {c["type"] for c in items})
    return len(items)


def hardware(work, compiler, target, rows, fault):
    code = success(invoke(work, [compiler, SOURCE.name], "--emit", target))
    direct = target in ("gates", "rtlil")
    if direct:
        (work / "dut.il").write_text(code)
        read = "read_rtlil dut.il"
        original = "raw.v"
    else:
        write_dut(work, code, target)
        read = yosys_read(target) + "; proc"
        original = "dut." + target
    run(work, "yosys", "-q", "-p",
        f"{read}; hierarchy -check -top Quant; check -assert; "
        "write_json raw.json; write_verilog -noattr raw.v; "
        "synth -top Quant -flatten -noabc; check -assert; scc -expect 0; "
        "write_json mapped.json; write_verilog -noattr mapped.v")
    if direct:
        check_language(work, "v", "raw")
    check_language(work, "v", "mapped")
    for file, loader in ((original, read), ("mapped.v", "read_verilog mapped.v")):
        prove(work, loader, fault)
        run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", file, "tb.sv")
        compare(rows, run(work, "vvp", "sim", timeout=60).splitlines(), fault)
    return dict(sha256=sha256(code.encode()).hexdigest(),
                raw=cells(work, "raw.json", target), mapped=cells(work, "mapped.json", None))


def measure(work, binaries, name=None):
    source = SOURCE.read_text()
    if name:
        before, after, witnesses, wrong = FAULTS[name]
        source = edit(source, before, after)
        rows = [(x, 4) for x in witnesses]
    else:
        rows = list(inputs())
    (work / SOURCE.name).write_text(source)
    prepare(work, rows)
    for engine, binary in binaries.items():
        simulate(work, binary, engine, rows, name)
    targets = {t: hardware(work, binaries["interpreter"], t, rows, name) for t in TARGETS}
    result = dict(source_sha256=sha256(source.encode()).hexdigest(), samples=len(rows),
                  vectors_sha256=digest(work / "vectors.jsonl"), targets=targets,
                  sat="counterexample" if name else "equivalent")
    if name:
        value, lane = rows[1]
        result["difference"] = dict(sample=2, value=value, lane=lane,
                                    expected=quantize(value, lane), actual=wrong)
    return result


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--orc", type=Path, help="also replay with the LLVM-enabled binary")
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    binaries = dict(interpreter=args.compiler.resolve(strict=True))
    if args.orc:
        binaries["orc"] = args.orc.resolve(strict=True)
    report = dict(engines={k: digest(v) for k, v in binaries.items()},
                  yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"),
                  spec_sha256=digest(SPEC))
    with TemporaryDirectory(prefix="xumi-quant-") as tmp:
        work = Path(tmp)
        (work / SPEC.name).write_bytes(SPEC.read_bytes())
        report["diagnostics"] = diagnostics(work, binaries["interpreter"])
        report["baseline"] = measure(work, binaries)
        report["faults"] = {name: measure(work, binaries, name) for name in FAULTS}
    if report["engines"] != {k: digest(v) for k, v in binaries.items()}:
        raise ValueError("compiler changed during replay")
    print(f"Quant: {report['baseline']['samples']} samples, {len(binaries)} engines,"
          f" 8 proofs, {len(FAULTS)} injected faults with exact first differences")
    if args.json:
        args.json.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
