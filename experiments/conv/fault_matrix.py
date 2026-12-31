"""Independently require the archived first mismatch on each hardware path."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage5.runner import edit
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest, version
from ..stage8b.system_hw.bench import replay
from ..syntax.verify_rtl import run, yosys_read
from .faults import FIRST, MUTATIONS
from .hardware import vectors
from .oracle import corpus
from .project import materialize, INPUTS, OUTPUTS

RESULTS = Path(__file__).with_name("results.json")
TARGETS = ("sv", "v", "rtlil", "gates")


def test_target(work, binary, rows, name, target, expected):
    sample, tag, pin = FIRST[name]
    width = OUTPUTS[pin]
    actual = f"{expected['actual']:0{width}b}"
    want = f"{expected['expected']:0{width}b}"
    if (expected["sample"] != sample or expected["tag"] != tag or expected["pin"] != pin
            or expected["phase"] != "after" or rows[sample-1]["after"][pin] != expected["expected"]
            or actual == want):
        raise ValueError(f"invalid prediction for {name}")
    message = f"sample {sample} after: {pin}={actual} expected {want}"
    cmd = materialize(work, binary)
    module, old, new = MUTATIONS[name]
    xumi = work / f"{module}.xdl"
    xumi.write_text(edit(xumi.read_text(), old, new))
    rtl = target in ("sv", "v")
    path = work / (f"input.{target}" if rtl else "input.il")
    path.write_text(success(invoke(work, cmd, "--emit", target, timeout=120)))
    read = yosys_read(target, "input") if rtl else "read_rtlil input.il"
    raw = "" if rtl else "write_verilog -noattr raw.v; "
    # An intentional wiring fault must reach simulation. It is not a legal
    # substitute for the separate structural checks of the original design.
    run(work, "yosys", "-q", "-p", f"{read}; hierarchy -check -top Conv; {raw}"
        "synth -flatten -noabc -top Conv; check -assert; write_verilog -noattr mapped.v",
        timeout=300)
    case = vectors(INPUTS, OUTPUTS, rows[:sample])
    for source in (path if rtl else work / "raw.v", work / "mapped.v"):
        try:
            replay(source, case)
        except ValueError as error:
            if str(error) != message:
                raise ValueError(f"{name} {target} {source.name}: wrong mismatch {error}") from error
        else:
            raise ValueError(f"{name} {target} {source.name}: missed mutation")
    return digest(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    if args.jobs < 1 or (args.json and args.json.resolve() in (compiler, RESULTS.resolve())):
        parser.error("need positive job count and a separate report file")
    rows, _ = corpus(quick=True)
    faults = json.loads(RESULTS.read_text())["mutations"]
    cases = list(product(MUTATIONS, TARGETS))
    tools = dict(compiler=digest(compiler), yosys=version("yosys", "-V"),
                 iverilog=version("iverilog", "-V"))

    def check(job):
        name, target = job
        with TemporaryDirectory() as tmp:
            result = test_target(Path(tmp), compiler, rows, name, target, faults[name])
            print(name, target, "raw + mapped PASS", flush=True)
            return result

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        outputs = {f"{name}/{target}": h for (name, target), h in zip(cases, pool.map(check, cases))}
    if digest(compiler) != tools["compiler"]:
        raise ValueError("compiler changed during replay")
    report = dict(tools=tools, replay_count=2*len(outputs), outputs=outputs,
                  first_differences_sha256=digest(RESULTS))
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
