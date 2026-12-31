"""Rebuild the known unsafe synthesis and wiring examples with the supplied default xumi."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from shutil import which
import subprocess
import sys

from ..stage33b.__main__ import digest
from ..stage36c import require
from ..stage42four.__main__ import fingerprint
from . import archive, current, four

ROOT = Path(__file__).resolve().parents[2]
STAGES = ("59packed", "60", "60pipe", "60ram")


def four_state(compiler, out):
    """Only the default emitter is part of the candidate. Exercise all eight configurations."""
    result = four.capture(compiler, out)
    ref = current("stage42four")
    for key in ("tools", "cases", "patterns"):
        require(result[key] == ref[key], f"42four: changed {key} since {ref['revision']}")
    return result["cases"]


def rebuild(stage, compiler, out, updated, model):
    options = {"59packed": ["--updated", updated], "60": ["--model-root", model.parent],
               "60pipe": [], "60ram": ["--model", model]}
    cmd = [sys.executable, "-m", "experiments.stage" + stage, "--compiler", compiler,
           "--out", out / stage, "--compare", *options[stage]]
    log = out / (stage + ".log")
    with log.open("wb") as stream:
        child = subprocess.run(cmd, cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT, timeout=900)
    require(child.returncode == 0, f"{stage}: exit {child.returncode}, see {log}")
    data = json.loads((out / stage / "results.json").read_bytes())
    identity = data["tools"] if stage in ("59packed", "60pipe") else data
    require(identity["compiler"] == digest(compiler), f"{stage}: wrong compiler")
    return data


def summarize(cases, reports, ref):
    probes = {}
    for name, case in cases.items():
        # A change to data-Z can precede the read-enable divergence.
        for first in case["default"]["transitions"]:
            delta = ref["patterns"][first["state"]]
            if "re-x" in delta or "re-z" in delta:
                require("re-x" in delta and "re-z" in delta, f"{name}: incomplete read-enable probe")
                break
        else:
            raise ValueError(f"{name}: missing read-enable divergence")
        probes[name] = dict(step=first["step"], entry=first["entry"], cycles=case["cycles"],
                            snapshots=case["default"]["snapshots"],
                            first={k: delta[k][0] for k in ("re-x", "re-z")})
    packed = reports["59packed"]
    bad = {f"m{row['mode']}d{row['stages']}": {k: row[k] for k in ("stock", "updated")}
           for row in packed["cases"]}
    safe = reports["60"]
    pipe = reports["60pipe"]["results"]
    ram = reports["60ram"]["cases"]
    # Compiler identities are checked in rebuild and recorded by the parent.
    # Keep the rest of each full historical comparison covered by a digest.
    hashes = {"42four": fingerprint(cases)}
    for stage, data in reports.items():
        clean = data.copy()
        if stage in ("59packed", "60pipe"):
            clean["tools"] = {k: v for k, v in data["tools"].items() if k != "compiler"}
        else:
            del clean["compiler"]
        hashes[stage] = fingerprint(clean)
    return dict(
        reports=hashes,
        # Omit the YoWASP builder's absolute SDK path. The full version and build
        # string are still compared above and hashed in reports["59packed"].
        tools=dict(ref["tools"], model=packed["tools"]["model"], stock=packed["tools"]["stock"],
                   updated=packed["tools"]["updated"].split(",", 1)[0] + ")"),
        F31=dict(status="four_state_divergence", default=probes),
        F39=dict(status="constant_zero", unsafe=bad, protected=safe["faults"],
                 replayed={name: row["replay"]["checked"] for name, row in safe["cases"].items()}),
        pipe={name: {k: row["leaf"][k] for k in ("first", "mismatches", "pins", "status")}
              for name, row in pipe.items()},
        ram={name: {k: row[k] for k in ("first", "mismatches", "pins", "status")}
             for name, row in ram.items()})


def expected(reference=archive.reference):
    ref = reference("stage42four")
    cases = {name: {k: v for k, v in row.items() if k != "word"}
             for name, row in ref["cases"].items()}
    return summarize(cases, {stage: reference("stage" + stage) for stage in STAGES}, ref)


def validate(report, reference=archive.reference):
    wanted = expected(reference)
    require(isinstance(report.get("reports"), dict), "71b: missing upstream reports")
    for stage, value in wanted["reports"].items():
        require(report["reports"].get(stage) == value, f"71b: stage{stage} evidence changed")
    require(fingerprint(report) == fingerprint(wanted),
            "71b: changed fault, missing observation, or tool mismatch")


def run(compiler: Path, orc: Path | None, out: Path) -> dict:
    """The ORC build does not participate in post-map model replay."""
    compiler = compiler.resolve(strict=True)
    before = digest(compiler)
    alt = os.environ.get("XUMI_UPDATED_YOSYS") or which("yowasp-yosys")
    require(alt, "set XUMI_UPDATED_YOSYS to the Yosys 0.72 executable")
    updated = Path(alt).resolve(strict=True)
    model = Path(os.environ.get("XUMI_ICE_ROOT", "/usr")) / "share/yosys/ice40/cells_sim.v"
    model = model.resolve(strict=True)
    out = out.resolve()
    out.mkdir(parents=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        tasks = {s: pool.submit(rebuild, s, compiler, out, updated, model) for s in STAGES}
        cases = four_state(compiler, out / "42four")
        reports = {s: job.result() for s, job in tasks.items()}
    require(digest(compiler) == before, "71b: compiler changed during replay")
    result = summarize(cases, reports, current("stage42four"))
    validate(result, current)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.compiler, None, args.out), indent=2, sort_keys=True))
