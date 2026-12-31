"""Host-side acceptance of a portable receiver; no compiler in the consumer namespace."""
import argparse
from dataclasses import replace
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import call, require
from experiments.stage92.mask.clients import edit
from experiments.stage92.mask.replay import FORMATS
from experiments.stage133bind.sandbox import isolate
from experiments.stage170.downstream import run
from experiments.stage171.cases import Case
from experiments.stage171.receiver import reject, verify

HERE = Path(__file__).resolve().parent


def stimulus():
    # rst, active, take, tail. Both probes share a tag, not a sample.
    yield 0b1111, 0xff
    for i, (tag, lo, hi) in enumerate([(0x21, 0xfe, 0x63), (0xa1, 0x7c, 0xf0),
                                       (0x67, 0x88, 0xff), (0x19, 0x8c, 0x3d)]):
        yield 0b0110, tag
        if i == 0:
            yield 0b0100, lo
        yield 0b0110, lo
        if i == 0:
            yield 0b0011, 0x5a
            yield 0b0101, hi
        yield 0b1111 if i == 2 else 0b0111, hi
    yield 0b0010, 0
    for tag in range(32):
        for probe in (0, 1):
            for index, byte in enumerate((probe << 7 | tag, tag * 7 + probe, 255 - tag * 3)):
                tail = int(index == 2)
                for _ in range((tag + index + probe) % 3):
                    yield 0b0100 | tail, byte
                yield 0b0110 | tail, byte


def rows(blue):
    """Evaluate a complete delivered packet at once; a reset discards partial packets."""
    group = []
    previous = None
    for flags, byte in stimulus():
        rst, active, take, tail = [int(bit) for bit in f"{flags:04b}"]
        row = dict(inputs=dict(rst=rst, active=active, take=take, tail=tail, payload=byte))
        if previous is not None:
            row["before"] = previous
        pulse = 0
        if rst:
            code = 0
            group.clear()
        elif active and take:
            group.append(byte)
            if tail:
                tag, lo, hi = group
                code = (tag ^ lo ^ hi) if blue else sum(group) % 256
                pulse = 1
                group.clear()
        previous = row["expect"] = dict(pulse=pulse, code=code)
        yield row
    require(not group, group)


def export(work, cmd, mode, *params):
    path = work / mode
    args = [*cmd, "export", "digest.xum", "--format", "sv", "--out", mode,
            "--example", "tb.sv", *params]
    manifest = json.loads(call(work, *args))
    call(work, *args, "--check")
    expected = "parametric" if mode == "parametric" else "fixed"
    require(manifest["mode"] == expected and manifest["top"] == "digest"
            and manifest["signature"]["parameters"] == {"PARITY": mode == "blue"}
            and manifest["compile_order"] == ["design.sv"]
            and manifest["example"] == "example.sv", manifest)
    require((path / "example.sv").read_bytes() == (HERE / "tb.sv").read_bytes(), mode)
    return (path / "design.sv").read_text()


def produce(work, exe, engine, cases):
    work.mkdir()
    for name in ("digest.xum", "tb.sv"):
        copyfile(HERE / name, work / name)
    cmd = [*isolate(exe, work), "/xumi"]
    err = call(work, *cmd, "digest.xum", "-P", "PARITY=2", "--emit", "sv", fails=True)
    require("E_PARAM: expected bool for PARITY, got 2" in err, err)
    packages = {"parametric": export(work, cmd, "parametric", "--parametric")}
    concrete = {}
    for case in cases:
        params = ["-P", "PARITY=" + str(case.params["PARITY"]).lower()]
        packages[case.name] = export(work, cmd, case.name, *params)
        dut = [*cmd, "digest.xum", *params]
        (work / "rows.jsonl").write_text("".join(json.dumps(row) + "\n" for row in case.rows))
        trace = call(work, *dut, "--engine", engine, "--sim", "rows.jsonl")
        observations = list(map(json.loads, trace.splitlines()))
        n = len(case.rows)
        require(observations.pop() == dict(status="ok", engine=engine, samples=n, checked=n), engine)
        for i, (got, want) in enumerate(zip(observations, case.rows, strict=True), 1):
            require(got == dict(sample=i, before=want.get("before"), after=want["expect"]),
                    (engine, case.name, i, got, want))
        concrete[case.name] = {fmt: call(work, *dut, "--emit", fmt) for fmt in FORMATS}
    return packages, concrete


def receive(work, case, design, mode):
    # Exercise the three actual SV files without producer files or a vector generator.
    work.mkdir()
    (work / "design.sv").write_text(design)
    copyfile(HERE / "tb.sv", work / "example.sv")
    flags = ["BLUE"] if case.params["PARITY"] else []
    if mode == "parametric":
        flags.append("PARAMETRIC")
    compile_tb = ["iverilog", "-g2012", *["-D" + f for f in flags], "-s", "tb", "-o", "sim"]
    wrapper = (HERE / "receiver.sv").read_text()
    wrong = edit(wrapper, ".take(take)", ".take(active)")
    (work / "receiver.sv").write_text(wrong)
    run(work, *compile_tb, "design.sv", "receiver.sv", "example.sv")
    failure = run(work, "vvp", "sim", fail=True)
    actual = "142" if case.params["PARITY"] else "180"
    require(f"cycle=6 after expected=000 actual={actual}" in failure, failure)
    (work / "receiver.sv").write_text(wrapper)
    run(work, *compile_tb, "design.sv", "receiver.sv", "example.sv")
    require(run(work, "vvp", "sim").strip() == "PASS 17", (case.name, mode))
    defines = "".join(f"`define {flag}\n" for flag in flags)
    cost = verify(work / "full", replace(case, top="receiver"), defines + design + wrapper)
    run(work, *compile_tb, "full/mapped.v", "example.sv")
    require(run(work, "vvp", "sim").strip() == "PASS 17", (case.name, mode, "mapped"))
    return cost


def check(x: Path, jit: Path) -> dict:
    cases = [Case(name, "digest", {"PARITY": blue},
                  dict(clk=1, rst=1, active=1, take=1, tail=1, payload=8),
                  dict(pulse=1, code=8), list(rows(blue)), 17)
             for name, blue in (("red", False), ("blue", True))]
    with TemporaryDirectory() as folder:
        work = Path(folder)
        baseline = produce(work / "native", x, "interpreter", cases)
        require(produce(work / "orc", jit, "orc", cases) == baseline, "different hardware")
        packages, concrete = baseline
        iv, ys = reject(work / "bad", packages["parametric"], "digest", {"PARITY": 2})
        require(iv == ys and iv.startswith("XUMI_INVALID_PARAMETER_"), (iv, ys))
        report = dict(rejected=dict(PARITY=2, native="E_PARAM", icarus=iv, yosys=ys))
        for case in cases:
            name = case.name
            costs = {fmt: verify(work / f"{name}-{fmt}", case, rtl, fmt)
                     for fmt, rtl in concrete[name].items()}
            for mode, key in [("fixed", name), ("parametric", "parametric")]:
                costs[mode] = receive(work / f"{name}-{mode}", case, packages[key], mode)
            gates, depth = (64, 16) if name == "red" else (24, 6)
            for fmt, count in costs.items():
                require(count["combinational"] <= gates and count["depth"] <= depth,
                        (name, fmt, count))
            report[name] = dict(samples=len(case.rows), observations=2 * len(case.rows) - 1,
                                delivered=sum(row["expect"]["pulse"] for row in case.rows),
                                take_active_fault=dict(edge=6, pulse=1, code=128 if name == "red" else 66),
                                hardware=costs)
        return report


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("x", type=Path)
    cli.add_argument("jit", type=Path)
    args = cli.parse_args()
    print(json.dumps(check(args.x, args.jit), indent=2))
