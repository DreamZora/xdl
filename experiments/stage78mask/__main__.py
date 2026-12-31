"""Exercise the interpreter, both RTL dialects and both RTLIL paths."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage78lang.replay import bench, call, digest, interpreter, require
from ..holdout import original
from . import BEFORE, CASES, CURRENT, HERE, expected, vectors


def simulate(work, file):
    mode = "-g2012" if file.endswith(".sv") else "-g2005"
    call(work, "iverilog", mode, "-s", "XMaskMerge", "-tnull", file)
    call(work, "iverilog", mode, "-s", "bench", "-o", "sim", file, "bench.v")
    return ["".join(line.split()) for line in call(work, "vvp", "sim").splitlines()]


def run(work, exe, source):
    (work/"rows.txt").write_text("\n".join(CASES)+"\n")
    inputs = dict(prior=1, replacement=1, mask=1)
    outputs = dict(merged=1, changed=1)
    (work/"bench.v").write_text(bench(inputs, outputs, "XMaskMerge", len(CASES)))
    rows = interpreter(work, [exe, original(HERE) / "Unknown.xdl", "--lib", source], outputs, list(vectors()))
    traces = {"interpreter": [row["merged"] + row["changed"] for row in rows]}
    for fmt in ("v", "sv", "rtlil", "gates"):
        file = "dut." + fmt
        (work/file).write_text(call(work, exe, source, "-P", "W=1", "--emit", fmt))
        setup = {"v": "read_verilog", "sv": "read_verilog -sv"}.get(fmt, "read_rtlil")
        script = (f"{setup} {file}; hierarchy -check -top XMaskMerge; check -assert; "
                  "write_verilog -noattr translated.v; synth -flatten -noabc; "
                  "check -assert; write_verilog -noattr synthesized.v")
        call(work, "yosys", "-q", "-p", script)
        traces[fmt] = simulate(work, file if fmt in ("v", "sv") else "translated.v")
        traces[fmt + "/synth"] = simulate(work, "synthesized.v")
    return dict(source=digest(source), traces=traces)


def verify(result):
    require(result["cases"] == list(CASES), "input order")
    paths = {"interpreter", "v", "sv", "rtlil", "gates"}
    paths |= {f"{name}/synth" for name in paths if name != "interpreter"}
    for name, source in (("before", BEFORE), ("after", CURRENT)):
        row = result[name]
        require(row["source"] == digest(source) and set(row["traces"]) == paths, name)
        for engine, trace in row["traces"].items():
            for case, got in zip(CASES, trace, strict=True):
                want = "xx" if name == "before" and case in ("x01", "x11") else expected(case)
                require(got == want, (name, engine, case, got, want))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--library-root", type=Path, default=CURRENT.parents[1])
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    implementation = (args.library_root/"trial/XMaskMerge.xdl").resolve(strict=True)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        result = dict(cases=list(CASES), compiler=digest(exe), probe=digest(original(HERE) / "Unknown.xdl"),
                      before=run(work, exe, BEFORE), after=run(work, exe, implementation))
    verify(result)
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
