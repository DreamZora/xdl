"""Rebuild the three filter encodings and check each against a run-length oracle."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile

from ..stage52.fixtures import copy_source
from ..stage54bind import require, run
from . import DEPTHS, FORMS, HERE, SOURCE, events, oracle


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def inspect_ir(ir, form, n):
    defs = ir.get("definitions", {"Filter": ir})
    instances = defs["Filter"].get("instances", {})
    expected = n-1 if form == "generated" else 0
    require(len(instances) == expected and all(t["definition"] == "Tap" for t in instances.values()),
            "instance count")
    state = registers = 0
    for key in ["Filter", *[item["definition"] for item in instances.values()]]:
        unit = defs[key]
        clock = unit["domains"]["default"]
        reset = clock["reset"]
        require(clock["edge"] == "falling" and reset["mode"] == "sync"
                and not reset["active_high"] and reset["priority"] == "before_update", clock)
        words = [s for s in unit["signals"].values() if s["role"] == "register"]
        state += sum(s["width"] for s in words)
        registers += len(words)
    require(state == (5 if form == "explicit" else n), "expanded state")
    require(registers == (2 if form == "packed" else state), "expanded register count")
    return dict(instances=expected, definitions=len(defs), declarations=registers, bits=state)


def replay(work, rtl, wanted):
    flags = "-g2012" if rtl.endswith(".sv") else "-g2005"
    run("iverilog", flags, "-s", "Filter", "-tnull", rtl, cwd=work)
    run("iverilog", flags, "-s", "Probe", "-o", "simulation", rtl, HERE / "probe.v", cwd=work)
    lines = run("vvp", "simulation", cwd=work).splitlines()
    for i, (sample, value) in enumerate(zip(lines, wanted, strict=True), 1):
        require(sample == f"{i} {value}", (work, rtl, sample, i, value))


def hardware(work, command, fmt, wanted):
    body = run(*command, "--emit", fmt, cwd=work)
    folder = work / fmt
    folder.mkdir()
    copyfile(work / "inputs.bin", folder / "inputs.bin")
    work = folder
    direct = fmt in ("rtlil", "gates")
    if direct:
        (work / "source.il").write_text(body)
        load = "read_rtlil source.il"
        rtl = "before.v"
        run("yosys", "-qp", load + "; check -assert; write_verilog -noattr before.v", cwd=work)
    else:
        rtl = "before." + fmt
        (work / rtl).write_text(body)
        load = ("read_verilog -sv " if fmt == "sv" else "read_verilog ") + rtl
    replay(work, rtl, wanted)
    run("yosys", "-qp", load + "; hierarchy -check -top Filter; flatten; synth -top Filter; "
        "check -assert; write_json net.json; write_verilog -noattr mapped.v", cwd=work)
    replay(work, "mapped.v", wanted)
    net = json.loads((work / "net.json").read_bytes())["modules"]["Filter"]
    cells = [v for v in net["cells"].values() if v["type"] != "$scopeinfo"]
    flops = [v for v in cells if "DFF" in v["type"]]
    for cell in flops:
        require(cell["type"] == "$_SDFFE_NN0P_" and
                cell["connections"]["C"] == net["ports"]["clk"]["bits"] and
                cell["connections"]["R"] == net["ports"]["rst_n"]["bits"], cell)
    return dict(export=sha256(body.encode()).hexdigest(), cells=Counter(v["type"] for v in cells),
                flops=len(flops), gates=len(cells)-len(flops), before=len(wanted), after=len(wanted))


def simulate(work, command):
    trace = run(*command, "--events", "inputs.jsonl", "--known-bits", "--batch-size", "256",
                cwd=work).splitlines()
    summary = json.loads(trace.pop())
    require(summary == dict(checked=0, engine="interpreter", events=len(trace), status="ok"), summary)
    for i, line in enumerate(trace, 1):
        sample = json.loads(line)
        require(sample["event"] == i, sample)
        output = sample["after"]["stable"]
        require(output["known"] in (0, 1) and output["value"] in (0, 1), output)
        yield str(output["value"]) if output["known"] else "x"


def faults(work, files, command, form, wanted):
    changes = {
        "rising": ("falling(clk)", "rising(clk)"),
        "inverted_reset": ("low(rst_n)", "high(rst_n)"),
        "unstalled_vote": ("sample & agreed ?", "agreed ?"),
    }
    changes["history"] = {
        "explicit": ("next d = sample ? c", "next d = sample ? b"),
        "packed": ("next history = sample ?", "next history = !sample ?"),
        "generated": ("d = tap[i - 1].q", "d = raw"),
    }[form]
    wrong = {}
    for name, (old, new) in changes.items():
        for key, text in files.items():
            (work/key).write_text(text.replace(old, new))
        got = list(simulate(work, command))
        differences = [i for i, pair in enumerate(zip(got, wanted, strict=True), 1) if pair[0] != pair[1]]
        require(bool(differences), (name, "undetected"))
        # Confirm the actual generated implementation exhibits the same fault.
        path = f"fault_{name}.v"
        (work / path).write_text(run(*command, "--emit", "v", cwd=work))
        replay(work, path, got)
        wrong[name] = dict(first=differences[0], mismatches=len(differences), rtl=digest(work/path))
    for key, text in files.items():
        (work/key).write_text(text)
    return wrong


def exercise(root, compiler, form, n):
    work = root / f"{form}-{n}"
    work.mkdir()
    command = [compiler, "Filter.xum"]
    sources = {}
    for src in sorted((SOURCE / form).glob("*.xdl")):
        path = copy_source(src, work)
        sources[path.name] = path.read_text()
        if path.name != "Filter.xum":
            command.extend(["--lib", path.name])
    if n == max(DEPTHS):
        for bad in [1, 6]:
            run(*command, "-P", f"N={bad}", "--emit", "ir", error="E_CONSTRAINT", cwd=work)
    command.extend(["-P", f"N={n}"])
    ir = inspect_ir(json.loads(run(*command, "--emit", "ir", cwd=work)), form, n)
    pins = list(events(n))
    wanted = list(oracle(n, pins))
    (work / "inputs.bin").write_text("".join("".join(map(str, pin))+"\n" for pin in pins))
    keys = ("clk", "rst_n", "sample", "raw")
    (work / "inputs.jsonl").write_text("".join(
        json.dumps(dict(inputs=dict(zip(keys, pin, strict=True))))+"\n" for pin in pins))
    for index, pair in enumerate(zip(simulate(work, command), wanted, strict=True), 1):
        require(pair[0] == pair[1], (form, n, index, pair))
    rtl = {fmt: hardware(work, command, fmt, wanted) for fmt in ("v", "sv", "rtlil", "gates")}
    require(all(info["flops"] == n for info in rtl.values()), (form, n, rtl))
    negative = faults(work, sources, command, form, wanted) if n == max(DEPTHS) else {}
    return dict(form=form, n=n, ir=ir, events=len(wanted), unknown=wanted.count("x"),
                pins=digest(work/"inputs.bin"), expected=sha256("".join(wanted).encode()).hexdigest(),
                files={path: digest(work/path) for path in sources}, hardware=rtl, faults=negative)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    work = args.out.resolve()
    work.mkdir(parents=True)
    compiler = args.compiler.resolve(strict=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [pool.submit(exercise, work, compiler, form, n) for n in DEPTHS for form in FORMS]
        cases = [job.result() for job in jobs]
    report = dict(compiler=digest(compiler), bench=digest(HERE / "probe.v"), cases=cases,
                  yosys=run("yosys", "-V").strip(), iverilog=run("iverilog", "-V").splitlines()[0])
    (work / "results.json").write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")
    if args.compare:
        prior = json.loads((HERE / "results.json").read_bytes())
        require(report == dict(prior, compiler=report["compiler"]), "filter changed")
    for row in cases:
        print(row["form"], row["n"], row["ir"], row["events"], row["faults"])


if __name__ == "__main__":
    main()
