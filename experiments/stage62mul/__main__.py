"""Compare three Xumi representations of an in-flight product pipeline."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from itertools import islice
import json
from pathlib import Path
import re
import shutil

from experiments.legacy_release import ROOT as V1
from ..stage52.fixtures import copy_source
from xumi_tools.coverage import require
from ..stage7d.measure import digest
from ..stage59source.__main__ import BENCH, ROWS, SOURCE, check_rtl, events, interpret, vectors
from ..syntax.verify_rtl import ToolFailure, check_language, run

HERE = Path(__file__).resolve().parent
GENERATED = V1 / "examples/stage62mul"
FORMS = dict(explicit=(SOURCE,), packed=(HERE.parent / "stage59packed/Product.xum",),
             generated=(GENERATED / "Product.xdl", GENERATED / "Stage.xdl"))
CASES = [(form, mode, n) for form in FORMS for mode in (1, 2) for n in (2, 3)]


def inventory(ir):
    if ir["format"] == "xumi-project-v1":
        definitions, top = ir["definitions"], ir["top"]
    else:
        definitions, top = {ir["module"]: ir}, ir["module"]
    registers = {}
    instances = {}

    def visit(path, name):
        inst = definitions[name]
        for field, signal in inst["signals"].items():
            if signal["role"] == "register":
                registers[path + "." + field] = signal["width"]
        for child, binding in inst.get("instances", {}).items():
            site = path + "." + child
            instances[site] = binding["definition"]
            visit(site, binding["definition"])

    visit(top, top)
    return dict(definitions=len(definitions), registers=registers, instances=instances,
                state_bits=sum(registers.values()))


def cold_start(work, cmd, n):
    stream = [dict(inputs=dict(clk=clk, rst=int(i == 0), a=2, b=5)) for i in range(6) for clk in (0, 1)]
    (work / "cold.jsonl").write_text("".join(json.dumps(e) + "\n" for e in stream))
    lines = run(work, *cmd, "--events", "cold.jsonl", "--known-bits").splitlines()
    expected = ["0000"] + ["xxxx"] * n + ["0000"] + ["000a"] * (4-n)
    require(len(lines) == 13, "cold sample count")
    levels = [v for before, after in zip(["xxxx", *expected[:-1]], expected, strict=True) for v in (before, after)]
    for raw, value in zip(lines[:-1], levels, strict=True):
        result = json.loads(raw)["after"]["result"]
        if value == "xxxx":
            require(result["known"] == 0, f"expected unknown: {raw}")
        else:
            require(result["known"] == 65535 and result["value"] == int(value, 16), raw)
    return expected


def mutants(form, text):
    def edited(old, new):
        require(text.count(old) == 1, old)
        return text.replace(old, new)

    if form == "explicit":
        return (edited("next first = product", "next first = rst ? 0 : product"),
                edited("let delayed = second }\n        else { let delayed = third",
                       "let delayed = first }\n        else { let delayed = second"))
    if form == "generated":
        return (edited("let feed[i] = product", "let feed[i] = rst ? 0 : product"),
                edited("delay[STAGES - 1]", "delay[STAGES - 2]"))
    return (edited(", product)", ", rst ? 0 : product)"),
            edited("slice(history, STAGES * 16 - 1, (STAGES - 1) * 16)",
                   "slice(history, (STAGES - 1) * 16 - 1, (STAGES - 2) * 16)"))


def faults(work, cmd, form, mode, n):
    signed = mode == 2
    stream = list(events(islice(vectors(signed, n), 26)))
    prefix = []
    for clk, rst, a, b, value in stream:
        trial = dict(inputs=dict(clk=clk, rst=int(rst), a=a, b=b))
        if value is not None:
            trial["expect"] = dict(result=value)
        prefix.append(json.dumps(trial) + "\n")
    (work / "prefix.jsonl").write_text("".join(prefix))
    flags = ["--events", "prefix.jsonl", "--known-bits"]
    run(work, *cmd, *flags)
    early = events(islice(vectors(signed, n-1), 26))
    short = next((i, x[-1], y[-1]) for i, (x, y) in enumerate(zip(stream, early), 1) if x[-1] != y[-1])
    index = 40 + 3*n
    expected = dict(clear=(index, stream[index-1][-1], 0), early=short)
    for (kind, numbers), text in zip(expected.items(), mutants(form, (work / cmd[1]).read_text()), strict=True):
        name = kind + ".xum"
        (work / name).write_text(text)
        try:
            run(work, cmd[0], name, *cmd[2:], *flags)
        except ToolFailure as exc:
            match = re.search(r"E_MISMATCH: event (\d+) signal=result expected=(\d+) actual=(\d+) ", str(exc))
            require(match and tuple(map(int, match.groups())) == numbers, str(exc))
        else:
            raise ValueError(f"missed {kind}")
    return {k: list(v) for k, v in expected.items()}


def prepare(work, compiler, form, mode, n):
    work.mkdir(parents=True)
    src, *libs = [copy_source(source, work) for source in FORMS[form]]
    cmd = [compiler, src.name, "-P", f"MODE={mode}", "-P", f"STAGES={n}"]
    for lib in libs:
        cmd.extend(["--lib", lib.name])
    return cmd


def hardware(work, cmd, cold, bits, n):
    outputs = {}
    for fmt in ("v", "sv", "rtlil", "gates"):
        direct = fmt in ("rtlil", "gates")
        path = fmt + ".il" if direct else "dut." + fmt
        (work / path).write_text(run(work, *cmd, "--emit", fmt))
        if direct:
            rtl = fmt + ".v"
            run(work, "yosys", "-qp", f"read_rtlil {path}; check -assert; write_verilog -noattr {rtl}")
        else:
            check_language(work, fmt)
            rtl = path
        outputs[fmt] = check_rtl(work, fmt, rtl, cold)
        outputs[fmt]["export"] = digest(work / path)

    run(work, "yosys", "-qp", "read_rtlil rtlil.il; hierarchy -check -top Product; flatten; "
        "check -assert; write_json flat.json; synth -top Product; check -assert; "
        "write_json synth.json; write_verilog -noattr synth.v")
    flat, synth = (json.loads((work / f).read_bytes())["modules"]["Product"]["cells"]
                   for f in ("flat.json", "synth.json"))
    width = sum(len(c["connections"]["Q"]) for c in flat.values() if c["type"] == "$dff")
    require(width == bits, f"initial register width {width}, expected {bits}")
    kinds = Counter(v["type"] for v in synth.values())
    require(kinds["$_SDFF_PP0_"] == 32 and kinds["$_DFF_P_"] == 16*n, f"wrong state: {kinds}")
    require(sum(len(c["connections"].get("Q", [])) for c in synth.values()) == 32+16*n, "hidden state")
    outputs["synth"] = check_rtl(work, "synth", "synth.v", cold)
    return outputs, kinds


def trial(root, compiler, form, mode, n):
    work = root / f"{form}-{mode}-{n}" / "dut"
    cmd = prepare(work, compiler, form, mode, n)
    ir = inventory(json.loads(run(work, *cmd, "--emit", "ir")))
    bits = 80 if form == "explicit" else 32 + 16*n
    require(ir["state_bits"] == bits, ir)
    cold = cold_start(work, cmd, n)
    errors = faults(work, cmd, form, mode, n)
    rows = list(vectors(mode == 2, n))
    require(len(rows) == ROWS, "incomplete stimulus")
    path = work.parent / "vectors.hex"
    path.write_text("".join(rows))
    trace = interpret(work, cmd, rows)
    outputs, cells = hardware(work, cmd, cold, bits, n)
    print(form, mode, n, bits, "bits", sum(cells.values()) - cells["$scopeinfo"], "cells", flush=True)
    return dict(form=form, mode=mode, stages=n, ir=ir, cold=cold, errors=errors, cells=cells,
                interpreter=trace, vectors=digest(path), hardware=outputs)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--jobs", type=int, default=4)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    root = args.out.resolve()
    root.mkdir(parents=True)
    compiler = args.compiler.resolve(strict=True)
    tools = {name: digest(Path(shutil.which(name))) for name in ("iverilog", "vvp", "yosys", "yosys-abc")}
    tools["compiler"] = digest(compiler)
    sources = {k: [digest(f) for f in files] for k, files in FORMS.items()}
    benches = [digest(BENCH), digest(HERE.parent / "stage59source/cold.v")]
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        jobs = [pool.submit(trial, root, compiler, *case) for case in CASES]
        cases = [job.result() for job in jobs]
    require(tools["compiler"] == digest(compiler), "compiler changed")
    report = dict(cases=cases, tools=tools, sources=sources, benches=benches)
    (root / "results.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    if args.compare:
        previous = json.loads((HERE / "results.json").read_bytes())
        previous["tools"]["compiler"] = tools["compiler"]
        require(report == previous, "changed representation or result")


if __name__ == "__main__":
    main()
