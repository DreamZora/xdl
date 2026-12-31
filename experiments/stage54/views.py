"""Check which same-named register is actually used before and after synthesis."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
REG = ROOT / "examples/stage9b"
BENCH = ROOT / "experiments/stage9b/register.sv"


def run(work, *args):
    return subprocess.check_output(args, cwd=work, text=True, timeout=60)


def prepare(work, compiler):
    rtl = run(work, compiler, REG / "SampleTop.xum", "--lib", REG / "SampleReg.xum",
              "--emit", "v", "--no-source-comments")
    reg, sep, top = rtl.partition("module SampleTop(")
    if not sep or reg.count("module SampleReg(") != 1 or reg.count("if (rst)") != 1:
        raise ValueError("revisit the register fixture for this emitter")
    (work / "top.v").write_text(sep + top)
    (work / "tb.sv").write_bytes(BENCH.read_bytes())
    variants = {"design": reg, "stale": reg.replace("if (rst)", "if (rst && enable)")}
    for name, body in variants.items():
        (work / name).mkdir()
        (work / name / "SampleReg.v").write_text(body)
    return {name: sha256(body.encode()).hexdigest() for name, body in variants.items()}


def replay(work, *inputs):
    run(work, "iverilog", "-g2012", "-s", "RegisterTest", "-Mmodule=inputs.txt",
        "-o", "test", *inputs, "tb.sv")
    rows = run(work, "vvp", "test").splitlines()
    # Index bits encode previous value, synchronous reset, enable and data.
    expected = [0 if i & 4 else (i & 1 if i & 2 else i >> 3) for i in range(16)]
    if len(rows) != len(expected):
        raise ValueError("missing register samples")
    failures = []
    for i, row in enumerate(rows):
        tag, index, value = row.split()
        if tag != "CASE" or int(index) != i or value not in ("0", "1"):
            raise ValueError(row)
        if int(value) != expected[i]:
            failures.append(i)
    return failures


def check(work, order):
    if order:
        sim = [arg for name in order for arg in ("-y", name)]
        synth = " ".join(f"-libdir {name}" for name in order)
        files = "top.v"
    else:
        sim, synth, files = ["design/SampleReg.v"], "", "top.v design/SampleReg.v"
    selected = order[0] if order else "design"
    wanted = f"{selected}/SampleReg.v"
    before = replay(work, "top.v", *sim)
    loaded = set((work / "inputs.txt").read_text().splitlines())
    if loaded != {"top.v", "tb.sv", wanted}:
        raise ValueError(loaded)
    run(work, "yosys", "-qp",
        f"read_verilog {files}; hierarchy -check -top SampleTop {synth}; "
        "synth -noabc; check -assert; write_json net.json; write_verilog -noattr net.v")
    net = json.loads((work / "net.json").read_bytes())
    source = net["modules"]["SampleReg"]["attributes"]["src"]
    if not source.startswith(wanted + ":"):
        raise ValueError(source)
    after = replay(work, "net.v")
    if before != after or before != ([] if selected == "design" else [12, 13]):
        raise ValueError((order, before, after))
    return dict(selected=wanted, rtl_mismatches=before, netlist_mismatches=after)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    exe = cli.parse_args().compiler.resolve(strict=True)
    with TemporaryDirectory() as directory:
        work = Path(directory)
        result = dict(sources=prepare(work, exe), cases={})
        for order in (("design", "stale"), ("stale", "design"), ()):
            result["cases"][" ".join(order) or "explicit"] = check(work, order)
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
