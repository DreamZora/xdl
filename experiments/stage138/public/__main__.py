"""Compare two explicit tables and their generated alternatives on the same requests."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import RUNTIME
from experiments.rtl_map.audit import require
from experiments.stage7a.runner import invoke, success
from experiments.stage119.__main__ import check_model, replay
from .oracle import vectors, widths


HERE = Path(__file__).resolve().parent


def isolated(work, compiler):
    # replay() invokes this prefix for the events and each of the four exports.
    # Only the host can run the HDL tools. No interpreter, scripts or repository
    # enter the namespace that runs xumi.
    args = [shutil.which("bwrap"), "--unshare-all", "--die-with-parent", "--clearenv"]
    if "INTERP" in subprocess.check_output(["readelf", "-Wl", compiler], text=True):
        for name in RUNTIME:
            path = Path("/lib/x86_64-linux-gnu") / name
            dest = Path("/lib64") / name if name.startswith("ld-") else path
            args.extend(["--ro-bind", path.resolve(strict=True), dest])
    return args + ["--ro-bind", compiler, "/xumi", "--bind", work, "/data",
                   "--chdir", "/data", "/xumi"]


def generate(work, cmd, top, rgb, parallel):
    policy = "parallel" if parallel else "arbitrate"
    text = (HERE / f"{top}.toml").read_text()
    if parallel != rgb:
        text = text.replace('"arbitrate"' if parallel else '"parallel"', f'"{policy}"')
    source = work / "table.toml"
    dest = "out"
    call = [*cmd, "memory", "generate", source.name, "--out", dest]
    source.write_text(text.replace("mask_grain = ", "mask_grain = 7 #"))
    bad = invoke(work, call)
    require(bad.returncode == 1 and "E_MEMORY_PLAN" in bad.stderr and "mask_grain" in bad.stderr
            and not bad.stdout and not (work / dest).exists(), bad)

    source.write_text(text)
    plan = json.loads(success(invoke(work, call)))
    banks = 4 if parallel else 2
    bits = banks * 3 * (24 if rgb else 12)
    require((plan["format"], plan["top"], plan["banks"], plan["ram_bits"],
             plan["policy"], plan["status"])
            == ("xumi-memory-plan-v1", top, banks, bits, policy, "generated"), plan)
    design, contract = (Path(dest) / f"{top}.{ext}" for ext in ("xumi", "json"))
    require(set((work / dest).iterdir()) == {work / design, work / contract}, plan)

    # The generated pair is checked for both source drift and a stale logical
    # port description. A failed check must preserve the offending files.
    for path in (work / design, work / contract):
        actual = path.read_text()
        if path.suffix == ".xum":
            broken = actual + "// edited externally\n"
        else:
            changed = json.loads(actual)
            changed["banks"][0]["depth"] += 1
            broken = json.dumps(changed)
        path.write_text(broken)
        stale = invoke(work, call, "--check")
        require(stale.returncode == 1 and not stale.stdout and "E_MEMORY_PLAN: stale" in stale.stderr
                and path.read_text() == broken, stale)
        if path.suffix == ".json":
            mismatch = invoke(work, cmd, "memory", design, "--check", contract)
            require(mismatch.returncode == 2 and not mismatch.stderr, mismatch)
            difference, = json.loads(mismatch.stdout)["differences"]
            require((difference["field"], difference["expected"], difference["actual"])
                    == ("depth", 4, 3), difference)
        path.write_text(actual)

    report = json.loads(success(invoke(work, call, "--check")))
    require(report["status"] == "checked", report)
    checked = json.loads(success(invoke(work, cmd, "memory", design, "--check", contract)))
    require(checked["status"] == "matched" and checked["checked"] == banks, checked)
    inventory = json.loads(success(invoke(work, cmd, "memory", design)))
    actual = {item["path"] for item in inventory["banks"]}
    expected = {f"{top}.bank_{w}_{r}" for w in range(banks // 2) for r in range(2)}
    require(actual == expected and inventory["ram_bits"] == bits, inventory)
    return design, dict(banks=banks, ram_bits=bits)


def exercise(work, compiler, rgb):
    top = "rgb_rows" if rgb else "coefficients"
    inputs, outputs = widths(rgb)
    result = {}
    for parallel in (True, False):
        policy = "parallel" if parallel else "arbitrate"
        root = work / top / policy
        root.mkdir(parents=True)
        cmd = isolated(root, compiler)
        rows, counts = vectors(rgb, parallel)
        design, item = generate(root, cmd, top, rgb, parallel)
        result[policy] = item
        item["counts"] = counts
        # Wrong scheduling is not a port-shape change. Find the first wrong
        # observable grant with the *other* policy's inputs and expected trace.
        wrong, _ = vectors(rgb, not parallel)
        fault = check_model(root, cmd + [design], wrong[:8], outputs)
        require(fault and fault[:3] == (2, "before", "grant"), (top, policy, fault))
        item["wrong_policy"] = fault
        item["generated"] = replay(root, cmd + [design], top, inputs, outputs, rows)
        if parallel == rgb:
            reference = top + ".xum"
            shutil.copyfile(HERE / "explicit" / reference, root / reference)
            item["explicit"] = replay(root, cmd + [reference], top, inputs, outputs, rows)

    for field in ("grant_0", "grant_1", "collision", "updated_grains"):
        require(result["parallel"]["counts"][field] == result["arbitrate"]["counts"][field],
                (top, field))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    exe = parser.parse_args().compiler.resolve(strict=True)
    with TemporaryDirectory() as tmp:
        results = {name: exercise(Path(tmp), exe, name == "rgb_rows")
                   for name in ("rgb_rows", "coefficients")}
        print(json.dumps(results, indent=2, sort_keys=True))
