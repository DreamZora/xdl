"""Cross module naming with a pre-synthesis write_verilog in isolated Yosys processes."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from ..r8.hardware.runner import FILES
from ..stage7d.measure import digest, version
from ..syntax.verify_rtl import run
from . import project, verify

TARGETS = ("rtlil", "gates")
# Yosys 0.52 help synth, -flatten -noabc, no LUT or other extra options.
STEPS = ("proc", "flatten", "opt_expr", "opt_clean", "check", "opt -nodffe -nosdff",
         "fsm", "opt", "wreduce", "peepopt", "opt_clean", "alumacc", "share", "opt",
         "memory -nomap", "opt_clean", "opt -fast -full", "memory_map", "opt -full",
         "techmap", "opt -fast")


def inputs(base, old, new):
    archive = json.loads((project.HERE/"results.json").read_text())
    pinned = archive["projects"]["dirty/handoff"]["outputs"]
    a = project.flat(base, "handoff", True)
    b = project.libraries(base/"packages", "handoff", a)
    result = {}
    for target in TARGETS:
        name = FILES[target]
        texts = {}
        for key, design, compiler in (("flat", a, old), ("library", b, new)):
            design.xumi(compiler, "--emit", target, "-o", name)
            if digest(design.work/name) != pinned[target][key]:
                raise ValueError(f"{target} {key} differs from the archived input")
            texts[key] = (design.work/name).read_text()
        texts["short"] = verify.unqualify(texts["library"])
        if len({verify.canonical(text) for text in texts.values()}) != 1:
            raise ValueError("different circuit")
        result[target] = texts
    return result


def hist(path):
    cells = json.loads(path.read_text())["design"]["num_cells_by_type"]
    cells.pop("$scopeinfo", None)
    return Counter(cells)


def removals(log):
    """Extract actual nested pass numbers and cell counts from native synth, not the probe."""
    active = ""
    result = {}
    for line in log.splitlines():
        match = re.match(r"\d+\.(\d+\.\d+)\. Executing (OPT_MERGE|OPT_CLEAN) pass", line)
        if match:
            active = "synth."+match[1]+" "+match[2]
        elif re.match(r"\d+\.", line):
            active = ""
        count = re.match(r"Removed (?:a total of )?(\d+) (?:unused )?cells", line)
        if active and count:
            result[active] = int(count[1])
    return result


def trial(base, text, prewrite, staged):
    base.mkdir(parents=True)
    (base/"input.il").write_text(text)
    commands = ["read_rtlil input.il", "hierarchy -check -top R8Top"]
    if prewrite:
        commands.append("write_verilog -noattr raw.v")
    if staged:
        commands.append("hierarchy -check -top R8Top")
        for i, step in enumerate(STEPS):
            commands.extend((step, f"tee -q -o {i}.json stat -json"))
    else:
        commands.append("synth -flatten -top R8Top -noabc")
    commands.extend(("check -assert", "scc -expect 0", "select -assert-none t:$mem*",
                     "tee -q -o end.json stat -json"))
    log = run(base, "yosys", "-Q", "-T", "-p", "; ".join(commands), timeout=600)
    if staged:
        return [hist(base/f"{i}.json") for i in range(len(STEPS))]
    return hist(base/"end.json"), removals(log)


def summary(a, b):
    return dict(direct=sum(a.values()), prewrite=sum(b.values()), extra=dict(b-a), missing=dict(a-b))


def analyze(raw, texts):
    report = {}
    for target in TARGETS:
        counts, steps, logs = {}, {}, {}
        for key, text in texts[target].items():
            pair = []
            for before in (False, True):
                cells, log = raw[target, key, before]
                if key == "library":
                    steps[before] = raw[target, "staged", before]
                    logs[before] = log
                    if steps[before][-1] != cells:
                        raise ValueError(f"{target} staged probe altered the final histogram")
                if cells != raw[target, "library", before][0]:
                    raise ValueError(f"{target} naming or provenance affects the matched comparison")
                pair.append(cells)
            counts[key] = dict(input_sha256=sha256(text.encode()).hexdigest(), **summary(*pair))
        stages = {}
        for i, (a, b) in enumerate(zip(steps[False], steps[True], strict=True)):
            stages[f"{i:02} {STEPS[i]}"] = summary(a, b)
        differences = {key: [n, logs[True][key]] for key, n in logs[False].items()
                       if key in logs[True] and n != logs[True][key]}
        report[target] = dict(matrix=counts, stages=stages, changed_removals=differences)
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--baseline", type=Path, required=True)
    cli.add_argument("--jobs", type=int, default=4)
    cli.add_argument("--save", type=Path)
    cli.add_argument("--compare", type=Path)
    options = cli.parse_args()
    old, new = options.baseline.resolve(strict=True), options.compiler.resolve(strict=True)
    tools = dict(baseline=digest(old), compiler=digest(new), yosys=version("yosys", "-V"))
    with TemporaryDirectory(prefix="xumi-order-") as tmp, ThreadPoolExecutor(options.jobs) as pool:
        base = Path(tmp)
        texts = inputs(base, old, new)
        tasks, raw = {}, {}
        for target in reversed(TARGETS):
            for key in ("library", "flat", "short", "staged"):
                for pre in (False, True):
                    text = texts[target]["library" if key == "staged" else key]
                    work = base/target/key/str(pre)
                    tasks[pool.submit(trial, work, text, pre, key == "staged")] = target, key, pre
        for task in as_completed(tasks):
            tag = tasks[task]
            raw[tag] = task.result()
            print(*tag, "done", flush=True)
        report = dict(tools=tools, comparisons=analyze(raw, texts))
    if options.compare:
        if report["comparisons"] != json.loads(options.compare.read_bytes())["comparisons"]:
            raise ValueError("changed synthesis measurements")
    if options.save:
        options.save.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
