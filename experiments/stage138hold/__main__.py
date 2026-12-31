"""Migrate a two-writer display palette and a paired threshold edit."""
import argparse
from copy import deepcopy
import json
from pathlib import Path

from experiments.holdout import submitted
from experiments.iteration.standalone import isolated_run
from experiments.stage7a.runner import invoke, success
from experiments.stage36a.oracle import require
from experiments.stage119.__main__ import check_model, replay
from .edit import verify
from .oracle import OUTPUTS, palette, ports
from .physical import physical


HERE = Path(__file__).resolve().parent


def emit(work, compiler, contract):
    cmd = [compiler, "memory", "generate", contract, "--out", "generated"]
    success(invoke(work, cmd))
    success(invoke(work, cmd, "--check"))
    return cmd


def build(work, compiler, depth, parallel):
    work.mkdir()
    template = (HERE / "palette.toml").read_text()
    spec = template.replace("depth = 5", f"depth = {depth}")
    if not parallel:
        spec = spec.replace("parallel", "arbitrate")
    contract = work / "palette.toml"
    contract.write_text(spec)
    cmd = emit(work, compiler, contract)
    source = work / "generated/palette.xum"
    info = json.loads(success(invoke(work, [compiler, "memory", source])))
    checked = json.loads(success(invoke(work, [compiler, "memory", source, "--check",
                                               source.with_suffix(".json")])))
    banks = info["banks"]
    require(checked["status"] == "matched" and checked["checked"] == len(banks), checked)
    names = {f"palette.bank_{w}_{r}" for w in range(2 if parallel else 1) for r in range(2)}
    require({x["path"] for x in banks} == names, banks)
    for bank in banks:
        read, write = bank["read"], bank["write"]
        require((bank["depth"], bank["width"], read["latency"], read["mode"], write["mask_bits"])
                == (depth, 16, 1, "read_old", 16), bank)
        for control in (read["control"], write["control"]):
            require((control["clock"], control["edge"]) == ("clk", "Rising"), control)
    return source, cmd


def negative(work, compiler, cmd):
    contract = work / "palette.toml"
    start = contract.read_text()
    source = work / "generated/palette.xum"
    original = source.read_text()
    problems = {}
    for label, text in (("granularity", start.replace("grain = 8", "grain = 3")),
                        ("policy", start.replace("parallel", "always_a"))):
        contract.write_text(text)
        result = invoke(work, [compiler, "memory", "generate", contract, "--out", "reject"])
        require(result.returncode == 1 and "E_MEMORY_PLAN:" in result.stderr and
                not (work / "reject").exists(), result)
        problems[label] = "E_MEMORY_PLAN"
        contract.write_text(start)
        success(invoke(work, cmd, "--check"))
    source.write_text(original + "// changed\n")
    stale = invoke(work, cmd, "--check")
    require(stale.returncode == 1 and "E_MEMORY_PLAN: stale" in stale.stderr and
            source.read_text() == original + "// changed\n", stale)
    problems["stale"] = "E_MEMORY_PLAN"
    source.write_text(original)
    success(invoke(work, cmd, "--check"))
    return problems


def mutations(work, compiler, source, other, rows):
    """Change physical connections at the client; keep reference values unchanged."""
    changes = dict(
        write_lane=lambda p: p.update(mask=(p["mask"] & 5) << 1 | (p["mask"] & 10) >> 1),
        read_lane=lambda p: p.update(ra=p["ra"] ^ 0x11),
        enable=lambda p: p.update(re=2*(p["re"] & 1) + (p["re"] >> 1)),
        priority=lambda p: None,
    )
    first = {}
    for label, change in changes.items():
        fault = deepcopy(rows)
        for row in fault:
            change(row["inputs"])
        design = other if label == "priority" else source
        diff = check_model(work, [compiler, design], fault, OUTPUTS)
        require(diff and diff[2] == ("grant" if label == "priority" else "q"), (label, diff))
        first[label] = diff
    require(check_model(work, [compiler, source], rows, OUTPUTS) is None, "recovery")
    return first


def exercise(work, compiler):
    small, large, results = {}, {}, {}
    for parallel in (True, False):
        key = "parallel" if parallel else "arbitrate"
        small[parallel], cmd = build(work / key, compiler, 5, parallel)
        if parallel:
            results["diagnostics"] = negative(work / key, compiler, cmd)
        large[parallel], _ = build(work / (key + "_256"), compiler, 256, parallel)
    (work / "palette.jsonl").write_bytes((HERE / "palette.jsonl").read_bytes())
    rejected = invoke(work, [compiler, small[False]], "--events", "palette.jsonl")
    require(rejected.returncode == 1 and len(rejected.stdout.splitlines()) == 2 and
            "E_MISMATCH: event 3 signal=grant expected=3 actual=1" in rejected.stderr, rejected)
    run = isolated_run(work, compiler)
    sample = run(small[True].relative_to(work), "--events", "palette.jsonl")
    last = json.loads(sample.splitlines()[-1])
    require(last == dict(checked=15, events=16, engine="interpreter", status="ok"), last)
    for parallel in (True, False):
        key = "parallel" if parallel else "arbitrate"
        folder = work / key
        rows, _, stats = palette(5, parallel)
        base = [compiler, HERE / "palette_grid.xum", "-P", f"POLICY={2-int(parallel)}"]
        direct = replay(folder, base, "palette_grid", ports(5), OUTPUTS, rows)
        source = small[parallel]
        generated = replay(folder, [compiler, source], "palette", ports(5), OUTPUTS, rows)
        faults = mutations(folder, compiler, source, small[not parallel], rows)
        results[key] = dict(small=dict(counts=stats, direct=direct, generated=generated,
                                       faults=faults))
    return results, large


def answers(work, compiler):
    data = {}
    for arm in ("source", "generated"):
        folder = work / ("edit_" + arm)
        folder.mkdir()
        answer = submitted(HERE / "answers") / arm
        if arm == "generated":
            emit(folder, compiler, answer / "config.toml")
            source = folder / "generated/thresholds.xum"
        else:
            source = answer / "thresholds.xum"
        data[arm] = verify(folder, compiler, source)
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True)
    xumi = args.compiler.resolve(strict=True)
    result, designs = exercise(out, xumi)
    result["answers"] = answers(out, xumi)
    for parallel, source in designs.items():
        key = "parallel" if parallel else "arbitrate"
        result[key]["hx8k"] = physical(out / key / "device", xumi, source, parallel)
    (out / "results.json").write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
