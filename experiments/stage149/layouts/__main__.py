"""Generate each layout in an empty namespace and compare to a flat table."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.rtl_map.audit import require
from experiments.stage7a.runner import invoke, success
from experiments.stage8b.simulation.trace import stimuli, validate
from experiments.stage119.__main__ import check_model, replay
from experiments.stage138.public.__main__ import isolated
from .oracle import CASES, vectors


def generate(work, cmd, case, baseline):
    path = work / "plan.toml"
    call = [*cmd, "memory", "generate", path.name, "--out", "bank"]
    fields = dict(module=case.name, writers=case.writers, **asdict(case))
    text = "".join(f"{key} = {json.dumps(value)}\n" for key, value in fields.items())
    path.write_text(text)
    if baseline:
        old = invoke(work, call)
        require(old.returncode == 1 and "E_MEMORY_PLAN" in old.stderr and
                f"unknown variant `{case.policy}`" in old.stderr and not old.stdout, old)
        require(not (work / "bank").exists(), "unexpected old delivery")
        return

    path.write_text(text.replace(f"writers = {case.writers}", f"writers = {3-case.writers}"))
    bad = invoke(work, call)
    require(bad.returncode == 1 and not bad.stdout and "E_MEMORY_PLAN" in bad.stderr
            and "writers" in bad.stderr and not (work / "bank").exists(), bad)
    path.write_text(text)
    plan = json.loads(success(invoke(work, call)))
    bits = case.capacity * case.readers
    depths = ([case.depth] if case.writers == 1 else [case.depth // 2, (case.depth + 1) // 2])
    expected = sorted(depths * case.readers)
    require((plan["policy"], plan["banks"], plan["ram_bits"]) ==
            (case.policy, len(expected), bits), plan)
    require(json.loads(success(invoke(work, call, "--check")))["status"] == "checked", plan)
    design = f"bank/{case.name}.xdl"
    checked = json.loads(success(invoke(work, cmd, "memory", design, "--check", f"bank/{case.name}.json")))
    require((checked["status"], checked["checked"]) == ("matched", len(expected)), checked)
    result = json.loads(success(invoke(work, cmd, "memory", design)))
    require(result["ram_bits"] == bits, result)
    require(sorted(item["depth"] for item in result["banks"]) == expected, result)
    for bank in result["banks"]:
        require(bank["width"] == case.width and bank["write"]["mask_bits"] == case.width
                and bank["read"]["mode"] == "read_old" and bank["read"]["latency"] == 1, bank)
    return [*cmd, design], expected


def verify(work, cmd, case, jit, simulate_only):
    dut, depths = generate(work, cmd, case, False)
    rows, counts = vectors(case)
    inputs, outputs = case.ports()
    require(counts["partial"] and counts["read_old"] and counts["empty_mask"], counts)
    if case.depth != 2:
        require(counts["invalid_read"] and counts["invalid_write"], counts)
    if case.writers == 2:
        require(counts["double"] and counts["collision"] and counts["same_row_disjoint"], counts)
        if case.depth > 2:
            require(counts["other_row_same_bank"], counts)

    # Switch the first writer to the neighbouring grain without changing grants.
    fault = rows[:3]
    fault[1] = dict(fault[1], inputs=dict(fault[1]["inputs"], mask=fault[1]["inputs"]["mask"] ^ 3))
    first = check_model(work, dut, fault, outputs)
    require(first and first[:3] == (3, "after", "q"), first)
    result = dict(cycles=len(rows), depths=depths, counts=counts, mask_fault=first)
    if simulate_only:
        diff = check_model(work, dut, rows, outputs)
        require(not diff, diff)
    else:
        result["synthesized"] = replay(work, dut, case.name, inputs, outputs, rows)
    if jit:
        (work / "events").write_text(stimuli(rows))
        lines = success(invoke(work, dut, "--events", "events", "--known-bits",
                               "--engine", "orc")).splitlines()
        status = json.loads(lines.pop())
        count = len(rows) * 2
        require(status == dict(engine="orc", status="ok", checked=0, events=count)
                and len(lines) == count, status)
        for i, line in enumerate(lines):
            event = json.loads(line)
            validate(event["after"], outputs, True)
            expected = rows[i // 2][("before", "after")[i % 2]]
            require(event["event"] == i + 1 and (i == 0 or event["after"] == expected),
                    (case.name, i + 1, event, expected))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--baseline", action="store_true")
    mode.add_argument("--static-orc", action="store_true")
    parser.add_argument("--simulation-only", action="store_true")
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    results = {}
    for case in CASES:
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            cmd = isolated(work, exe)
            if args.baseline:
                generate(work, cmd, case, True)
                results[case.name] = "E_MEMORY_PLAN"
            else:
                results[case.name] = verify(work, cmd, case, args.static_orc, args.simulation_only)
    print(json.dumps(results, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
