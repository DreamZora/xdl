"""Rebuild the known unsafe synthesis and wiring examples with the supplied default xdl."""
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
from ..stage42four import CASES, vectors
from ..stage42four.__main__ import fingerprint, replay

ROOT = Path(__file__).resolve().parents[2]
STAGES = ("59packed", "60", "60pipe", "60ram")


def reference(stage):
    path = ROOT / "experiments" / ("stage" + stage) / "results.json"
    return json.loads(path.read_bytes())


def four_state(compiler, out):
    """Only the default emitter is part of the candidate. Exercise all eight configurations."""
    out.mkdir()
    ref = reference("42four")
    old = reference("39four")["cases"]
    tools = {k: Path(which(k)) for k in ("yosys", "yosys-abc", "iverilog", "vvp")}
    for k in ("techmap.v", "simlib.v"):
        tools[k] = tools["yosys"].parent.parent / "share/yosys" / k
    require({k: digest(p) for k, p in tools.items()} == ref["tools"], "42four: tool mismatch")
    cases = {}
    for args in CASES:
        mode, writes, depth = args
        name = f"{mode}-{writes}-4x{depth}"
        rows, raw, _ = vectors(*args)
        patterns = [{}]
        actual = replay(out / name, compiler, "default", args, tools["simlib.v"],
                        old[name]["sha256"], patterns)
        # The original archive interns identical deltas across *two* builds. Compare
        # the complete per-probe differences before using the archive's indices.
        for transition in actual["transitions"]:
            delta = patterns[transition["state"]]
            transition["state"] = ref["patterns"].index(delta)
        cases[name] = dict(source=digest(out / name / "Ram.xdl"), vectors=fingerprint(rows),
                           oracle=fingerprint(raw), cycles=sum(len(v.splitlines()) for v in rows.values()),
                           default=actual)
        require(cases[name] == {k: v for k, v in ref["cases"][name].items() if k != "word"},
                f"42four: changed input or replay for {name}")
    result = dict(compiler=digest(compiler), tools=ref["tools"], cases=cases)
    (out / "results.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return cases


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


def summarize(cases, reports):
    ref = reference("42four")
    probes = {}
    for name, case in cases.items():
        first = case["default"]["transitions"][0]
        delta = ref["patterns"][first["state"]]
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


def expected():
    cases = {name: {k: v for k, v in row.items() if k != "word"}
             for name, row in reference("42four")["cases"].items()}
    return summarize(cases, {stage: reference(stage) for stage in STAGES})


def validate(report):
    require(fingerprint(report) == fingerprint(expected()),
            "71b: changed fault, missing observation, or tool mismatch")


def run(compiler: Path, orc: Path | None, out: Path) -> dict:
    """The ORC build does not participate in post-map model replay."""
    compiler = compiler.resolve(strict=True)
    before = digest(compiler)
    alt = os.environ.get("XDL_UPDATED_YOSYS") or which("yowasp-yosys")
    require(alt, "set XDL_UPDATED_YOSYS to the Yosys 0.72 executable")
    updated = Path(alt).resolve(strict=True)
    model = Path(os.environ.get("XDL_ICE_ROOT", "/usr")) / "share/yosys/ice40/cells_sim.v"
    model = model.resolve(strict=True)
    out = out.resolve()
    out.mkdir(parents=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        tasks = {s: pool.submit(rebuild, s, compiler, out, updated, model) for s in STAGES}
        cases = four_state(compiler, out / "42four")
        reports = {s: job.result() for s, job in tasks.items()}
    require(digest(compiler) == before, "71b: compiler changed during replay")
    result = summarize(cases, reports)
    validate(result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.compiler, None, args.out), indent=2, sort_keys=True))
