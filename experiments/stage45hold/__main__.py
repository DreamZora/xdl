"""Replay the sealed controller, checking compatibility, first errors and cost."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ..baselines.runner import FORMATS, check_fault, hardware
from ..rtl_map.audit import require
from ..stage5.runner import edit
from ..stage6a.oracle import _check, _samples, vectors_text
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest, version
from ..stage13.cases import Case
from ..stage13.hardware import logic
from .oracle import difference, reference


HERE = Path(__file__).resolve().parent
TOP = "HexScan"
FILE = TOP + ".xum"
SEAL = "cb483ddac6e10d8de0ccc4eb8656523b2275749676a5778d4f65d16611f7785e"
ARMS = {"legacy": ("legacy", "baseline"), "ordinary": ("default", "baseline"),
        "typed": ("default", "typed")}
MUTATIONS = {"stroke": ("digit == 6 ? 125", "digit == 6 ? 61"),
             "select": ("? selected : 0", "? (selected ^ 3) : 0"),
             "bypass": ("? pending : frame", "? (load ? word : pending) : frame"),
             "blank": ("(lit & visible)", "((lit | first) & visible)")}


def sealed():
    require(digest(HERE / "SHA256SUMS") == SEAL, "changed sealed manifest")
    manifest = "".join(f"{digest(HERE / name)}  {name}\n" for name in ("contract.md", "oracle.py"))
    require((HERE / "SHA256SUMS").read_text() == manifest, "changed sealed contract or oracle")
    case = Case(TOP, {}, dict(clk=1, rst=1, advance=1, load=1, word=12),
                dict(segments=8, select_digit=2), reference(), 26)
    first = json.loads((HERE / "first.json").read_text())
    require(first["vectors"] == sha256(vectors_text(case).encode()).hexdigest(), "changed vectors")
    for row in first["commands"]:
        variant = Path(row["cmd"][1]).parent.name
        require(row["source"] == digest(HERE / variant / FILE), "source differs from first draft")
    return case


def negatives(work, builds):
    source = (HERE / "typed" / FILE).read_text()
    refusals = {}
    for name, compiler, text, code, locator, token in (
        ("legacy", "legacy", source, "E_SYNTAX", "let glyph:", ":"),
        ("overflow", "default", edit(source, "8 ? 127", "8 ? 128"), "E_RANGE", "8 ? 128", "128"),
        ("untyped", "default", edit(source, "glyph: uint[7]", "glyph"), "E_TYPE", "14 ?", "?"),
    ):
        (work / FILE).write_text(text)
        line, = [i for i, row in enumerate(text.splitlines(), 1) if locator in row]
        column = text.splitlines()[line-1].index(locator) + len(locator) - len(token) + 1
        result = invoke(work, [builds[compiler], FILE], "--emit", "ir")
        require(result.returncode == 1 and not result.stdout and
                result.stderr.startswith(f"{FILE}:{line}:{column}: {code}: ") and
                result.stderr.rstrip().endswith(f"(end column {column+len(token)})"), result.stderr)
        refusals[name] = result.stderr.strip()
    return refusals


def engine(work, exe, name, case, fault):
    cmd = [exe, FILE]
    result = invoke(work, cmd, "--sim", "vectors.jsonl", "--engine", name, "--batch-size", "37")
    if fault:
        check_fault(result, cmd, case, fault)
        return "detected"
    lines = success(result).splitlines()
    n = len(case.vectors)
    require(len(lines) == n+1, "wrong replay length")
    _samples(case, lines[:-1])
    _check(lines[-1], dict(samples=n, checked=n, status="ok", engine=name), "engine")
    return sha256(result.stdout.encode()).hexdigest()


def artifacts(work, cmd):
    outputs = {}
    verify = ["--verify-map", "netmap"]
    for target in ("netmap", "ir", *FORMATS):
        text = success(invoke(work, cmd, "--emit", target))
        (work / target).write_text(text)
        outputs[target] = dict(bytes=len(text.encode()), sha256=digest(work / target))
        if target in FORMATS:
            verify += ["--verify-" + target, target]
    checked = json.loads(success(invoke(work, cmd, *verify)))
    require(checked["ok"] and set(checked["verified"]) == {"map", *FORMATS}, "unverified artifacts")
    mapping = json.loads((work / "netmap").read_text())
    require(mapping["sources"] == {FILE: digest(work / FILE)}, "wrong source")
    ir = json.loads((work / "ir").read_text())
    regs = {name: row["width"] for name, row in ir["signals"].items() if row["role"] == "register"}
    require(regs == dict(pending=12, frame=12, slot=2), "registers changed")
    for signal, width in (("glyph", 7), ("selected", 2)):
        entry = ir["signals"][signal]
        require(entry["role"] == "wire" and entry["type"] == f"uint[{width}]", "wire type")
    return dict(outputs=outputs, nodes=len(ir["nodes"]), state_bits=sum(regs.values()))


def trial(work, builds, arm, case, mutation, quick):
    compiler, folder = ARMS[arm]
    cmd = [builds[compiler], FILE]
    text = (HERE / folder / FILE).read_text()
    fault = None
    if mutation:
        text = edit(text, *MUTATIONS[mutation])
        fault = difference(mutation)
    (work / FILE).write_text(text)
    row = dict(source=digest(work / FILE), bytes=len(text.encode()),
               interpreter=engine(work, cmd[0], "interpreter", case, fault), hardware={})
    if arm != "legacy":
        row["orc"] = engine(work, builds["jit"], "orc", case, fault)
    if fault:
        row["first_difference"] = fault
    else:
        row.update(artifacts(work, cmd))
    if not quick:
        for target in FORMATS:
            emitted = success(invoke(work, cmd, "--emit", target)) if fault else (work / target).read_text()
            hardware(work, SimpleNamespace(GRAPH=case.graph), case, target, emitted,
                     fault, case.state_bits)
            mapped = json.loads((work / "mapped.json").read_text())["modules"][case.name]
            cost = logic(mapped)
            if not fault:
                require(cost["flops"] == case.state_bits, f"unexpected state {cost}")
            row["hardware"][target] = "detected" if fault else cost
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=Path("target/p43"))
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    builds = {key: (args.base / key / "release/xumi").resolve(strict=True)
              for key in ("legacy", "default", "jit")}
    case = sealed()
    report = dict(builds={key: digest(binary) for key, binary in builds.items()},
                  samples=len(case.vectors), seal=SEAL, arms={})
    if not args.quick:
        report["tools"] = dict(yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"))
    with TemporaryDirectory(prefix="xumi-scan-") as tmp:
        work = Path(tmp)
        (work / "vectors.jsonl").write_text(vectors_text(case))
        report["refusals"] = negatives(work, builds)
        for arm in ARMS:
            row = trial(work, builds, arm, case, None, args.quick)
            row["faults"] = {key: trial(work, builds, arm, case, key, args.quick) for key in MUTATIONS}
            report["arms"][arm] = row
    require(report["builds"] == {k: digest(v) for k, v in builds.items()}, "compiler changed")
    legacy, ordinary, typed = (report["arms"][arm] for arm in ARMS)
    for key in ("interpreter", "outputs", "hardware"):
        require(legacy[key] == ordinary[key], f"incompatible old source {key}")
    for key in ("interpreter", "orc"):
        require(ordinary[key] == typed[key], f"migration changed {key}")
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.json:
        args.json.write_text(text + "\n")
    else:
        print(text)


if __name__ == "__main__":
    main()
