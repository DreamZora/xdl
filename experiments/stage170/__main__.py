"""Producer and receiver run in disjoint namespaces. Only the completed bundle crosses over."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from typing import NamedTuple

from experiments.stage78lang.replay import call, require
from experiments.stage92.mask.clients import edit
from experiments.stage141events.__main__ import sandbox
from .cases import cases
from .downstream import run, synthesize


# A domain-specific symptom has two observations: the pin change, then the before-edge assertion.
class Fault(NamedTuple):
    file: str
    search: str
    replacement: str
    rule: str
    pin_row: int
    expected: int
    actual: int
    assertion_row: int


FAULTS = {
    "capture": [
        Fault("Trial.xum", "if TAG_MSB {", "if !TAG_MSB {", "low_tag", 4, 1, 8192, 5),
        Fault("Trial.xum", "flush ? History.zero", "(flush & en) ? History.zero", "cleared", 5, 0, 1, 6),
    ],
    "relay": [
        Fault("relay.xum", "word = first.result", "word = code", "round_trip", 2, 0, 92, 4)
    ],
}


def example(case):
    # The public smoke bench is self-contained. For this replay only, append the
    # remaining oracle samples to the same testbench before delivering the copy.
    text = case.files["example.v"]
    if case.top == "capture":
        more = []
        for row in case.rows[12:]:
            x = row["inputs"]
            bits = "".join(str(x[k]) for k in ("rst", "flush", "en", "valid"))
            more.append(f"tick(4'b{bits}, {x['data']}, {row['expect']['frame']});")
        return edit(text, "// Additional samples", "\n        ".join(more))
    return text


def verify(work, cmd, case, engine, fault=None, short=False):
    rows = case.rows[:2] if short else case.rows
    stimuli = "".join(json.dumps(dict(inputs=r["inputs"])) + "\n" for r in rows)
    result = subprocess.run([*cmd, *case.args, "--verify", "--engine", engine, "--sim", "-"],
                            cwd=work, input=stimuli, capture_output=True, text=True, timeout=60)
    require(result.returncode == int(bool(fault)) and not result.stderr, (case.top, result.stderr))
    report = json.loads(result.stdout)
    require(report["engine"] == engine and report["rows"] == len(rows), report)
    if fault:
        first = report["first"]
        require((first["name"], first["phase"], first["row"]) == (fault.rule, "before", fault.assertion_row),
                (first, fault))
    rules = {rule["name"]: rule for rule in report["rules"] if rule["name"] in case.rules}
    require(set(rules) == set(case.rules), rules)
    for rule in rules.values():
        require(rule["phase"] == "before" and rule["unknown"] == 0, rule)
        if short:
            require(rule["status"] == "untriggered", rule)
        elif not fault:
            require(rule["status"] == "bounded_pass" and rule["checked"] > 0, rule)
    return rules


def receive(work, case, fmt, manifest):
    require(json.loads((work / "manifest.json").read_text()) == manifest, manifest)
    design = "design." + fmt
    require(manifest["mode"] == "fixed" and manifest["language"] == fmt
            and manifest["compile_order"] == [design] and manifest["top"] == case.top
            and manifest["example"] == "example.v" and manifest["map"] == "map.json", manifest)
    require((work / "example.v").read_text() == example(case), case.top)
    check = manifest["verification"]
    require(check["required"] == sorted(case.rules) and check["execution"] == "not_run"
            and check["file"] == "checks.v", check)
    exports = {r["name"]: r["module"] for r in check["rules"] if r["status"] == "exported"}
    require(exports == {name: "XumiCheck_" + name for name in case.rules}, exports)
    if case.top == "capture":
        missing, = [r for r in check["rules"] if r["status"] == "unsupported"]
        require(missing["name"] == "direct" and missing["phase"] == "after" and missing["reason"]
                and check["status"] == "partial", check)
    else:
        require(check["status"] == "exported", check)
    definitions = json.loads((work / "map.json").read_text())["definitions"]
    child, root = manifest["definitions"]
    require(set(definitions) == {child, root} and root == case.top, definitions.keys())
    if case.top == "capture":
        require(definitions[child]["parameters"] == dict(W=13, EXTRA=2, TAG_MSB=False), child)
    rtl = (work / design).read_text().splitlines()
    signature = manifest["signature"]
    domain = signature["domains"]["default"]
    require(domain["edge"] == "rising" and domain["clock"] == "clk" and
            domain["reset"]["signal"] == "rst" and domain["reset"]["active_high"]
            and domain["reset"]["mode"] == "sync", domain)
    for side, group in [("inputs", {"clk": 1} | case.inputs), ("outputs", case.outputs)]:
        require({k: v["width"] for k, v in signature[side].items()} == group, signature[side])
        for pin in group:
            at = definitions[root]["signals"][pin][fmt]
            line = rtl[at["line"]-1]
            require(line[at["column"]-1:at["end_column"]-1] == pin, (line, at))
    return manifest["verification"]["status"]


def opportunities(case, rows):
    # Determine exactly which rows require a decision from the original inputs.
    history = []
    for row in case.rows[:rows]:
        x = row["inputs"]
        if x["rst"]:
            history.clear()
        if case.top == "relay":
            yield (len(history) >= 2,)
        else:
            marker = (len(history) >= 3 and history[-3]["valid"] and not history[-3]["data"]
                      and all(i["en"] and not i["flush"] for i in history[-3:]))
            clear = bool(history and history[-1]["flush"])
            hold = bool(history and not clear and not history[-1]["en"])
            yield marker, clear, hold
        if not x["rst"]:
            history.append(x)


def simulate(work, case, source, native=None, fault=None, short=False):
    dialect = "-g2012" if source.endswith(".sv") else "-g2005"
    flags = ["-DXUMI_CHECK", "checks.v"] if native else []
    if short:
        flags.append("-DSHORT")
    run(work, "iverilog", dialect, "-s", "tb", "-o", "sim", source, *flags, "example.v")
    log = run(work, "vvp", "sim").splitlines()
    rows = 2 if short else len(case.rows)
    errors = [line for line in log if line.startswith("MISMATCH ")]
    if fault:
        require(errors and errors[0] == f"MISMATCH {fault.pin_row} after {fault.expected} {fault.actual}"
                and f"FAIL {rows}" in log, (fault, errors[:2], log[-3:]))
    else:
        require(not errors and f"PASS {rows}" in log, (source, errors[:2], log[-5:]))
    checks = [line.split()[1:] for line in log if line.startswith("CHECK ")]
    require(len(checks) == (rows if native else 0), (source, len(checks)))
    if native:
        for row, (values, expected) in enumerate(zip(checks, opportunities(case, rows), strict=True), 1):
            require(values[0] == str(row) and len(values) == len(case.rules) + 1
                    and set(values[1:]) <= {"000", "110", "111"}
                    and tuple(v[1] == "1" for v in values[1:]) == expected,
                    (source, row, values, expected))
        for i, name in enumerate(case.rules, 1):
            rule = native[name]
            bits = [row[i] for row in checks]
            failures = [j for j, v in enumerate(bits, 1) if v == "111"]
            require(rule["triggered"] == sum(v[0] == "1" for v in bits)
                    and rule["checked"] == sum(v[1] == "1" for v in bits)
                    and rule["failures"] == len(failures)
                    and (rule["first"]["row"] if rule["first"] else None) ==
                    (failures[0] if failures else None), (rule, failures[:3], bits[:20]))


def deliver(case, root, cmd, fmt, variant):
    path = root / variant
    options = ["export", *case.args, "--format", fmt, "--out", "/out/" + variant,
               "--example", "example.v"]
    for name in case.rules:
        options.extend(["--require", name])
    manifest = json.loads(call(root, *cmd, *options))
    require(json.loads(call(root, *cmd, *options, "--check")) == manifest, variant)
    status = receive(path, case, fmt, manifest)
    run(path, "sha256sum", "-c", "SHA256SUMS")
    source = "design." + fmt
    run(path, "iverilog", "-g2012" if fmt == "sv" else "-g2005", "-tnull", "-s", case.top, source)
    return path, options, status


def check(work, case, exe, engine):
    prod, out = work / "producer", work / "out"
    prod.mkdir()
    out.mkdir()
    for name, text in case.files.items():
        (prod / name).write_text(text)
    (prod / "example.v").write_text(example(case))
    box = sandbox(exe, prod)
    publish = [*box[:-1], "--bind", out, "/out", "/xumi"]
    rules = verify(work, box, case, engine)
    cold = verify(work, box, case, engine, short=True)
    (prod / "stim.jsonl").write_text("".join(json.dumps(row) + "\n" for row in case.rows))
    trace = call(work, *box, *case.args, "--engine", engine, "--sim", "stim.jsonl")
    total = len(case.rows)
    require(json.loads(trace.splitlines()[-1]) ==
            dict(engine=engine, checked=total, samples=total, status="ok"), case.top)
    errors = ["missing_rule"] + (["direct"] if case.top == "capture" else [])
    for name in errors:
        error = call(work, *publish, "export", *case.args, "--format", "sv", "--out", "/out/bad",
                     "--require", name, fails=True)
        require("E_EXPORT_RULE" in error and name in error and not (out / "bad").exists(), error)
    stats = {"rows": total, "samples": 2*total - 1, "rejected": errors,
             "before_checks": {k: v["checked"] for k, v in rules.items()},
             "two_row_prefix": {k: v["status"] for k, v in cold.items()}, "faults": {}}
    for fmt in ("v", "sv"):
        path, options, status = deliver(case, out, publish, fmt, fmt)
        source = "design." + fmt
        stats["verification"] = status
        # Drop the monitor blocks from the hand-written source, leaving all hardware intact.
        top = prod / case.args[0]
        orig = top.read_text()
        top.write_text(orig.split("    verify", 1)[0] + "}\n")
        without = call(work, *box, *case.args, "--emit", fmt)
        top.write_text(orig)
        require((path / source).read_text() == without, (case.top, fmt, "hardware changed"))
        for fault in FAULTS[case.top]:
            changed = prod / fault.file
            original = changed.read_text()
            changed.write_text(edit(original, fault.search, fault.replacement))
            failed = verify(work, box, case, engine, fault)
            bad, _, _ = deliver(case, out, publish, fmt, fmt + "-" + fault.rule)
            simulate(bad, case, source, failed, fault)
            stats["faults"][fault.rule] = dict(after=fault.pin_row, expected=fault.expected, actual=fault.actual,
                                          assertion_before=fault.assertion_row)
            changed.write_text(original)
            call(work, *publish, *options, "--check")
        # A valid map from another revision is still the wrong map.
        mapping = path / "map.json"
        clean = mapping.read_bytes()
        other = bad / "map.json"
        require(clean != other.read_bytes(), (fmt, "mutation did not move a source location"))
        shutil.copyfile(other, mapping)
        require("map.json: FAILED" in run(path, "sha256sum", "-c", "SHA256SUMS", fail=True), fmt)
        msg = call(work, *publish, *options, "--check", fails=True)
        require("E_STALE" in msg and "map.json" in msg, msg)
        mapping.write_bytes(clean)
        call(work, *publish, *options, "--check")
        run(path, "sha256sum", "-c", "SHA256SUMS")
        simulate(path, case, source)
        simulate(path, case, source, cold, short=True)
        simulate(path, case, source, rules)
        stats[fmt] = synthesize(path, source, fmt, case.top, dict(clk=1) | case.inputs, case.outputs)
        simulate(path, case, "mapped.v", rules)
    for fmt in ("rtlil", "gates"):
        path = out / fmt
        path.mkdir()
        (path / "design.il").write_text(call(work, *box, *case.args, "--emit", fmt))
        (path / "example.v").write_text(example(case))
        stats[fmt] = synthesize(path, "design.il", fmt, case.top, dict(clk=1) | case.inputs, case.outputs)
        for source in ("before.v", "mapped.v"):
            simulate(path, case, source)
    require(all(stats[k]["flops"] == case.flops for k in ("v", "sv", "rtlil", "gates")), stats)
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--jit", type=Path)
    options = parser.parse_args()
    report = {}
    for exe, engine in ((options.compiler, "interpreter"), (options.jit, "orc")):
        if exe is None:
            continue
        report[engine] = {}
        for case in cases():
            with TemporaryDirectory() as tmp:
                result = check(Path(tmp), case, exe.resolve(strict=True), engine)
                report[engine][case.top] = result
    if options.jit:
        require(report["interpreter"] == report["orc"], "engine-specific results")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
