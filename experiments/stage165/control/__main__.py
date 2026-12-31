"""Exercise the independent control tasks on their baselines, fixes and negative controls."""
import argparse
import json
from pathlib import Path
from shutil import copyfile
import subprocess
from tempfile import TemporaryDirectory

from .oracle import CONFIGS, FILES, HERE, check, command, design, encode, invoke, score, vectors


# Each control still compiles, satisfies the public examples and stays within its state budget.
MUTANTS = {
    "feature": ("zone_row.xum", "bit_at(permit, i)", "bit_at(permit, i - 2 * $floor_div(i, 2))"),
    "fix": ("station.xum", "accept requests(allowed & replies.ready)",
            "accept requests(allowed & (replies.ready | (order.slot == 2)))"),
    "refactor": ("indicator.xum", "!trip & !load & tick & last_tick", "!trip & tick & last_tick"),
}
PUBLIC = {"feature": (34, "event 20 signal=warning expected=0 actual=1"),
          "fix": (42, "event 34 signal=ready expected=0 actual=1"),
          "refactor": (26, None)}


def exercise(exe, task, work, *, orc, hardware):
    root = HERE/task
    spec = json.loads((root/"case.json").read_text())
    assert sorted(p.name for p in (root/"solution").glob("*.xum")) == sorted(spec["edit"])
    assert spec["top"] == FILES[0]
    for name in FILES:
        start = root/"start"/name
        copyfile(start if start.exists() else HERE/"project"/name, work/name)
    for name in ("public.jsonl", "review.json", "wiring.json"):
        copyfile(root/name, work/name)
    count, error = PUBLIC[task]
    public, _ = vectors(*CONFIGS[0], gated=task == "feature", public=True)
    assert (work/"public.jsonl").read_text() == encode(public[:count])
    cmd = [exe, *design(), "--events", "public.jsonl"]
    p = subprocess.run(cmd, capture_output=True, text=True, cwd=work, timeout=30)
    if error:
        assert p.returncode == 1 and error in p.stderr, (task, p.returncode, p.stderr)
    else:
        assert p.returncode == 0 and json.loads(p.stdout.splitlines()[-1])["checked"] == count
    result = {"events": count, "start_mismatch": error}
    if task == "fix":
        result["faulty_hardware"] = check(exe, task, work, orc=orc, hardware=hardware, baseline=True)

    review = [exe, "assist", *design(), "--review", "review.json", "--path", spec["path"]]
    (work/"base.json").write_text(invoke(work, review))
    draft = [*review, "--baseline", "base.json", "--full"]
    for file in spec["edit"]:
        draft.extend(["--replace", f"{file}={root/'solution'/file}"])
    outcome = json.loads(invoke(work, draft))["review"]
    old = outcome["diff"]["old"]["metrics"]["register_bits"]
    new = outcome["diff"]["new"]["metrics"]["register_bits"]
    assert outcome["tests"]["delivery"]["checked"] == count
    assert outcome["wiring"]["status"] == "matched"
    assert (old, new) == (104, 64 if task == "refactor" else 104)
    if task == "refactor":
        assert old > outcome["budget"]["limits"]["register_bits"]
    name, good, bad = MUTANTS[task]
    source = (root/"solution"/name).read_text()
    assert source.count(good) == 1
    (work/"mutant.xum").write_text(source.replace(good, bad))
    variant = draft.copy()
    variant[variant.index(f"{name}={root/'solution'/name}")] = f"{name}=mutant.xum"
    admitted = json.loads(invoke(work, variant))["review"]
    assert admitted["status"] == "checked" and admitted["selection"]["scope"] == "full"

    for file in spec["edit"]:
        copyfile(root/"solution"/file, work/file)
    result["solution"] = score(exe, task, work, orc=orc, hardware=hardware)
    copyfile(work/"mutant.xum", work/name)
    first = {}
    for cfg in CONFIGS:
        rows, _ = vectors(*cfg, gated=task == "feature")
        p = subprocess.run([*command(exe, *cfg), "--events", "-"], input=encode(rows), cwd=work,
                           timeout=30, capture_output=True, text=True)
        if p.returncode == 0:
            assert json.loads(p.stdout.splitlines()[-1])["checked"] == len(rows)
        else:
            assert p.returncode == 1 and "E_MISMATCH: event" in p.stderr, (task, cfg, p.stderr)
            first[str(cfg)] = p.stderr.split("E_MISMATCH: ")[1].split(" inputs=")[0]
    assert first, f"hidden checks failed to reject {task} mutation"
    result["missed_public"] = first
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--orc", action="store_true")
    parser.add_argument("--hardware", action="store_true")
    args = parser.parse_args()
    results = {}
    # The original station is shared by feature and refactor; fix restores it.
    for task in ("fix", "feature", "refactor"):
        with TemporaryDirectory() as tmp:
            results[task] = exercise(args.exe.resolve(strict=True), task, Path(tmp),
                                     orc=args.orc, hardware=args.hardware)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
