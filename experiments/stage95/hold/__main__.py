"""Reproduce the frozen loom migration and both unmodified fault-reader drafts."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report
from experiments.stage13.hardware import logic
from experiments.stage7a.runner import check_ports
from experiments.stage78lang.replay import bench, call, require
from experiments.stage91.widths.cost import FORMATS, run_xumi

from . import FORMS, HERE, LIB, ROOT, observations
from .oracle import FAULTS, LOOM_IN, LOOM_OUT, READER_OUT, WIDTHS, loom, reader


def history():
    # Check the original files, not just the order of the published commits.
    snapshots = {
        "164d11d3": ["registration.md"],
        "890cf455": ["../range/lib/std/bits.xum", "../range/lib/std/select_range.xum"],
        "42b731f1": ["task.md", "oracle.py", "direct/loom.xum", "edit/task.md",
                     "edit/fault_reader.xum.in", "edit/check.sh"],
        "900ea068": ["reuse/loom.xum"],
        "8de49239": [f"edit/{style}/first.{ext}" for style in FORMS for ext in ("xum", "txt")],
    }
    previous = None
    for rev, paths in snapshots.items():
        if previous:
            subprocess.run(["git", "merge-base", "--is-ancestor", previous, rev], cwd=ROOT, check=True)
        for name in paths:
            path = (HERE / name).resolve()
            original = str(path.relative_to(ROOT)).replace(".xum", ".xdl")
            frozen = call(ROOT, "git", "show", f"{rev}:{original}")
            # Only names and source references migrated; preserve every other byte.
            mapped = frozen
            if path.suffix in {".md", ".py", ".sh"} or path.name == "bits.xum":
                mapped = mapped.replace(".xdl", ".xum").replace("XDL", "Xumi")
                mapped = mapped.replace("target/release/xdl", "target/release/xumi").replace("```xdl", "```xumi")
            require(mapped == path.read_text(), path)
        previous = rev


def mutations(work, command, source, rows):
    result = {}
    for key, (old, new) in FAULTS.items():
        require(source.count(old) == 1, old)
        (work / "bad.xum").write_text(source.replace(old, new))
        job = subprocess.run([command[0], "bad.xum", *command[2:], "--sim", "inputs.jsonl"],
                             cwd=work, timeout=60, text=True, capture_output=True)
        sample, want, got = next((i, a["expect"], b["expect"])
                                 for i, (a, b) in enumerate(zip(rows, loom(key)), 1) if a != b)
        pin = next(k for k in LOOM_OUT if want[k] != got[k])
        line, text = next((i, s) for i, s in enumerate(source.splitlines(), 1)
                          if s.strip().startswith(f"drive {pin} = "))
        column = text.index(" = ") + 4
        desc = f"sample {sample} phase=after signal={pin} expected={want[pin]} actual={got[pin]}"
        prefix = f"bad.xum:{line}:{column}: E_MISMATCH: {desc} inputs="
        require(job.returncode == 1 and prefix in job.stderr and
                len(job.stdout.splitlines()) == sample - 1, (key, job.stderr))
        result[key] = f"{line}:{column}: {desc}"
    return result


def hardware(work, xumi, top, inputs, outputs, rows):
    """Drive the original emitted formats and the flattened one-bit netlists."""
    stimuli, expected = [], []
    for row in rows:
        for phase in (("before", "expect") if "clk" in inputs else ("expect",)):
            values = dict(row["inputs"], clk=int(phase == "expect"))
            stimuli.append("".join(f"{values[k]:0{w}b}" for k, w in inputs.items()))
            # The very first pre-reset observation is all unknown, not don't-care.
            expected.append([f"{row[phase][k]:0{w}b}" if phase in row else "x" * w
                             for k, w in outputs.items()])
    (work / "rows.txt").write_text("\n".join(stimuli) + "\n")
    (work / "bench.v").write_text(bench(inputs, outputs, top, len(stimuli)))
    costs = {}
    for fmt, read in FORMATS.items():
        source = "dut." + fmt
        (work / source).write_text(xumi("--emit", fmt))
        call(work, "yosys", "-qp",
             f"{read} {source}; hierarchy -check -top {top}; proc; check -assert; "
             "write_verilog -noattr raw.v; synth -flatten -noabc; check -assert; "
             "scc -expect 0; write_verilog -noattr mapped.v; write_json mapped.json")
        module = json.loads((work / "mapped.json").read_bytes())["modules"][top]
        check_ports(module, inputs, outputs)
        cost = logic(module)
        require(cost["flops"] == (30 if top == "loom" else 0), (top, cost))
        costs[fmt] = cost
        for design in (source if fmt in ("sv", "v") else "raw.v", "mapped.v"):
            flag = "-g2012" if design.endswith(".sv") else "-g2005"
            call(work, "iverilog", flag, "-s", "bench", "-o", "sim", design, "bench.v")
            lines = call(work, "vvp", "sim").splitlines()
            for i, (line, want) in enumerate(zip(lines, expected, strict=True), 1):
                require(line.split() == want, (fmt, design, i, line, want))
    return costs


def score(work, compiler, form, width=None, *, library=LIB):
    reuse = form == "reuse"
    if width is None:
        top, inputs, outputs = "loom", LOOM_IN, LOOM_OUT
        path, rows = HERE / form / "loom.xum", list(loom())
        params, options = dict(W=23, K=6, N=5), []
    else:
        top, outputs = "fault_reader", READER_OUT
        inputs = dict(report=width, mark=7, at_end=1, poll=1, invert=5)
        path, rows = HERE / "edit" / form / "first.xum", list(reader(width))
        params, options = dict(W=width, K=7, N=5), ["-P", f"W={width}"]
        header = (path.parent.parent / "fault_reader.xum.in").read_text().split("{")[0]
        require(path.read_text().split("{")[0].removeprefix("import std.bits as bit_ops\n\n")
                == header, "changed interface or parameter constraints")
    command = [compiler, path, *options]
    if reuse:
        command.extend(["--library-root", library])

    def xumi(*args):
        return run_xumi(work, *command, *args, notice=reuse)

    design = json.loads(xumi("--emit", "ir"))
    definitions = design.get("definitions", {top: design})
    instances = definitions[top].get("instances", {})
    require(len(instances) == int(reuse) and len(definitions) == 1 + int(reuse), form)
    if reuse:
        child = definitions[next(iter(instances.values()))["definition"]]
        require(child["parameters"] == params and child["source"] == str(library / "std/select_range.xum"),
                child["source"])
        raw = json.loads(xumi("--emit", "map"))["definitions"][top]
        refs = {r for signal in raw["signals"].values() for v in signal.get("drivers", {}).values()
                for r in v["references"]}
        require({f"{next(iter(instances))}.{pin}" for pin in ("valid", "value")} <= refs, refs)

    (work / "inputs.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    lines = xumi("--sim", "inputs.jsonl").splitlines()
    for line, want in zip(lines, observations(rows), strict=True):
        require(json.loads(line) == want, (line, want))
    source = path.read_text()
    faults = mutations(work, command, source, rows) if top == "loom" else {}
    result = hardware(work, xumi, top, inputs, outputs, rows)
    active = "stroke" if top == "loom" else "responded"
    value = "hooks" if top == "loom" else "code"
    bad = "fault" if top == "loom" else "bad_mark"
    completed = [r["expect"][value] for r in rows if r["expect"][active]]
    print(top, form, width or 23, len(rows), result, flush=True)
    return dict(samples=len(rows), accepted=len(completed), legal_zero=completed.count(0),
                rejected=sum(r["expect"][bad] for r in rows), faults=faults,
                caller_lines=sum(bool(line.strip()) and not line.strip().startswith("//")
                                 for line in source.splitlines()),
                nodes=sum(len(d["nodes"]) for d in definitions.values()), hardware=result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    parser.add_argument("--record", type=new_report, metavar="NEW_FILE")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    history()
    cases = {}
    with TemporaryDirectory() as directory:
        work = Path(directory)
        for width in (None, *WIDTHS):
            key = f"reader_{width}" if width else "loom"
            cases[key] = {form: score(work, compiler, form, width) for form in FORMS}
        tools = dict(compiler=call(work, compiler, "--version").strip(),
                     yosys=call(work, "yosys", "-V").strip(),
                     iverilog=call(work, "iverilog", "-V").splitlines()[0])
    archive = HERE / "results.json"
    if args.record:
        save_report(args.record, json.dumps(dict(tools=tools, cases=cases), indent=2) + "\n")
    else:
        expected = json.loads(archive.read_bytes())
        if tools != expected["tools"]:
            print("Different tools:", tools)
        require(cases == expected["cases"], "results differ from archive")


if __name__ == "__main__":
    main()
