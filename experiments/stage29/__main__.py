"""Compare full-key and inactive-member reuse on the stage-20 edit sequence."""

import argparse
from hashlib import sha256
import importlib.util
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

import xumi_tools.project as trial
from xumi_tools.project import ProjectError, digest, encoded
from experiments.logical_project.__main__ import (
    ALL, FIXTURE, STEPS as ORIGINAL, edit, inspect, percentiles, require,
)

BASE = "0c6e7f33b841ea8264e0d06bf66e3f2828c82f8cc64844d9ab3cdb298b3851e4"
REPO = Path(__file__).resolve().parents[2]
STEPS = [*ORIGINAL[:6], ("private", ALL, None), ("undo_private", [], None), *ORIGINAL[6:]]
MODES = ["base_cold", "trial_hot", "trial_cold", "base_hot"]
# Each pair occurs equally often in either order, each mode once per position.
ORDERS = [[MODES[(i + j) % 4] for j in (0, 1, 3, 2)] for i in range(4)]


def load_base(path):
    """Import only the known project package from the fixed comparison revision."""
    path.mkdir()
    for file in ("__init__.py", "build.py", "manifest.py", "sources.py"):
        content = subprocess.check_output(["git", "show", f"{BASE}:xdl_tools/project/{file}"], cwd=REPO)
        (path / file).write_bytes(content)
    spec = importlib.util.spec_from_file_location("_stage29_base", path / "__init__.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def change(root, name):
    if name in ("private", "undo_private"):
        leaf = (FIXTURE / "lib/Leaf.xum").read_text()
        if name == "private":
            leaf = leaf.replace("a = a, b = b", "a = b, b = a")
        (root / "lib/Leaf.xum").write_text(leaf)
    else:
        edit(root, name)


def measured(module, manifest, compiler, cache):
    options = dict(events=True, cache=cache, write_lock=True)
    if module is trial:
        options["reuse_unused"] = True
    start = perf_counter_ns()
    try:
        value = module.build(manifest, compiler, **options)
    except module.ProjectError as exc:
        value = ProjectError(exc.code, str(exc), **exc.context)
    return value, (perf_counter_ns() - start) // 1000


def cache_files(cache):
    return {str(p.relative_to(cache)): digest(p) for p in cache.rglob("*") if p.is_file()}


def run_round(base, compiler, index):
    with TemporaryDirectory() as temp:
        root = shutil.copytree(FIXTURE, Path(temp) / "workspace")
        lock = root / "xumi.lock"
        results = {}
        for i, (name, misses, code) in enumerate(STEPS):
            change(root, name)
            offset = (i + index) % len(MODES)
            sample = dict(first=MODES[offset])
            values, locks = {}, {}
            for mode in ORDERS[offset]:
                version, temperature = mode.split("_")
                cache = Path(temp) / version if temperature == "hot" else None
                if code:
                    before = lock.read_bytes(), cache_files(cache) if cache else {}
                module = base if version == "base" else trial
                values[mode], sample[mode + "_us"] = measured(module, root / "xumi.toml", compiler, cache)
                locks[mode] = lock.read_bytes()
                if code:
                    require(before == (locks[mode], cache_files(cache) if cache else {}),
                            f"{name} {mode} published a failed build")
            require(len(set(locks.values())) == 1, f"{name}: lock differs")
            cold = values["base_cold"]
            inspect(name, ALL, code, cold, values["trial_cold"])
            original = inspect(name, misses, code, cold, values["base_hot"])
            expected = [] if name == "unused" else misses
            candidate = inspect(name, expected, code, cold, values["trial_hot"])
            if not code:
                original["trial_hits"] = candidate["hits"]
                original["trial_rebuilt"] = candidate["rebuilt"]
            original["lock_sha256"] = sha256(locks["base_cold"]).hexdigest()
            results[name] = original, sample
        return results


def stats(samples):
    result = {m + "_us": percentiles(samples, m) for m in MODES}
    diffs = [{"saved_us": s["base_hot_us"] - s["trial_hot_us"]} for s in samples]
    result["saved_us"] = percentiles(diffs, "saved")
    result["faster"] = sum(d["saved_us"] > 0 for d in diffs)
    return result


def totals(steps, rounds):
    rows = [{m + "_us": sum(step["samples"][i][m + "_us"] for step in steps.values())
             for m in MODES} for i in range(rounds)]
    return dict(stats(rows), **{key: sum(len(step.get(key, [])) for step in steps.values())
                                for key in ("hits", "rebuilt", "trial_hits", "trial_rebuilt")})


def verify(report):
    rounds, steps = report["rounds"], report["steps"]
    require(report["base"] == BASE and rounds >= 4 and rounds % 4 == 0, "baseline or balance")
    require(report["orders"] == ORDERS, "order design")
    require(set(steps) == {name for name, _, _ in STEPS}, "step set")
    initial = steps["initial"]
    for i, (name, misses, code) in enumerate(STEPS):
        row = steps[name]
        samples = row["samples"]
        require(len(samples) == rounds and all(
            s["first"] == MODES[(i + j) % 4] and min(s[m + "_us"] for m in MODES) > 0
            for j, s in enumerate(samples)), f"{name}: samples")
        require(row["stats"] == stats(samples), f"{name}: stats")
        if code:
            require(row["code"] == code and "hits" not in row and "trial_hits" not in row, name)
            if code == "E_MISMATCH":
                event = row["event"]
                require([event[k] for k in ("index", "signal", "expected", "actual")]
                        == [4, "sum", 29, 30], f"{name}: first failure")
            continue
        for prefix, expected in (("", misses), ("trial_", [] if name == "unused" else misses)):
            require(row[prefix + "rebuilt"] == expected and
                    row[prefix + "hits"] == sorted(set(ALL) - set(expected)), name)
        changed = [k for k in ALL if row["unit_keys"][k] != initial["unit_keys"][k]]
        require(changed == ([] if name == "initial" else misses), f"{name}: full keys")
        changed = [k for k in ALL if row["signature_sha256"][k] != initial["signature_sha256"][k]]
        require(changed == (["low"] if name == "interface" else []), f"{name}: signature")
        require((row["lock_sha256"] != initial["lock_sha256"]) == bool(misses and name != "initial"),
                f"{name}: lock")
        require((row["artifacts_sha256"] != initial["artifacts_sha256"])
                == (name in ("private", "implementation", "interface", "alternate")), name)
        require((row["trace_sha256"] != initial["trace_sha256"]) == (name == "alternate"), name)
    require(report["totals"] == totals(steps, rounds), "totals")


def run(compiler, rounds):
    require(rounds >= 4 and rounds % 4 == 0, "rounds must be a positive multiple of four")
    steps = {}
    identity = digest(compiler)
    with TemporaryDirectory() as temp:
        base = load_base(Path(temp) / "base")
        for i in range(rounds):
            for name, (result, sample) in run_round(base, compiler, i).items():
                row = steps.setdefault(name, dict(result=result, samples=[]))
                require(row["result"] == result, f"{name}: inconsistent round {i}")
                row["samples"].append(sample)
    require(identity == digest(compiler), "compiler changed")
    for row in steps.values():
        row.update(row.pop("result"), stats=stats(row["samples"]))
    report = dict(base=BASE, compiler=identity, platform=platform.system() + "-" + platform.machine(),
                  python=platform.python_version(), rounds=rounds, orders=ORDERS, steps=steps,
                  totals=totals(steps, rounds))
    verify(report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--rounds", type=int, default=20)
    parser.add_argument("--json", type=Path, required=True)
    args = parser.parse_args()
    report = run(args.compiler.resolve(strict=True), args.rounds)
    with args.json.open("xb") as stream:
        stream.write(encoded(report))
    print("unused", report["steps"]["unused"]["stats"])
    print("total", report["totals"])


if __name__ == "__main__":
    main()
