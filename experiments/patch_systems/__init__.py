"""Qualify both complete system replays against the signed-off 1.0.0 observations."""
from pathlib import Path
import subprocess

from ..stage72 import digest, require
from ..stage72scale.compare import compare
from ..stage74systems import LENGTHS
from ..stage83systems import read
from .replay import CLI, FAULTS, STEPS, fingerprint

HERE = Path(__file__).resolve().parent
REFERENCE = HERE.parent/"release_systems/results"
DRIVERS = ("patch_systems/__main__.py", "patch_systems/replay.py", "release_systems/stream.py",
           "stage72scale/__main__.py", "stage72scale/cases.py", "stage72scale/replay.py",
           "stage72scale/inventory.py", "stage74systems/__init__.py", "stage74systems/__main__.py")


def runner(revision):
    return {name: digest(subprocess.check_output(["git", "show", revision+":experiments/"+name],
                                                  cwd=HERE)) for name in DRIVERS}


def validate_case(case, name, reference):
    saved = case["cli"]
    require(fingerprint(saved) == fingerprint(reference)
            and case["vectors"]["full"] == saved["vectors"], name+" CLI input or observation")
    require(set(case["exports"]) == set(CLI) and all(
        a["bytes"] > 0 and len(bytes.fromhex(a["sha256"])) == 32 for a in case["exports"].values()),
        name+" exports")
    steps, expected = case["steps"], case["expected"]
    require(set(steps) == set(STEPS) and set(expected) == {"full", "short", "fault"}
            and len(set(expected.values())) == 3, name+" sequence")
    start = steps["build"]
    require("trace_sha256" not in start and start["rebuilt"] and not start["reused"]
            and start["artifact_sha256"] == steps["repair"]["artifact_sha256"], name+" repair")
    for step, row in steps.items():
        if step == "fault":
            index, signal = FAULTS[name]
            diag = row["diagnostic"]
            event = diag["event"]
            require(row["ok"] is False and "artifact_sha256" not in row and diag["code"] == "E_MISMATCH"
                    and event["index"] == index and event["phase"] == "after" and event["signal"] == signal
                    and event["kind"] == ("event" if saved["events"] else "sample")
                    and event["actual"] ^ event["expected"] == 1
                    and diag["primary"]["file"] == case["project"]["top"]
                    and diag["secondary"]["file"] == "fault.jsonl" and diag["secondary"]["line"] == index
                    and saved["injected"] == "E_MISMATCH: "+diag["message"].split(" inputs=")[0]
                    and row["trace_sha256"] == expected["fault"], name+" V1 fault")
            continue
        require(row["ok"] is True and row["plan_reused"] is (step not in ("build", "first"))
                and row["timing_rebound"] is (step == "build"), name+" plan")
        if step != "build":
            key = "short" if step in ("first", "short") else "full"
            require(row["trace_sha256"] == expected[key] and not row["rebuilt"]
                    and sorted(row["reused"]) == sorted(start["rebuilt"]), name+" replay")
    return dict(rows=saved["rows"], signals=saved["signals"], before=saved["before"],
                first_error=saved["injected"], definitions=len(start["rebuilt"]),
                observations=saved["observations"], exports=fingerprint(case["exports"]))


def validate(run):
    package = run["package"]
    compiler = package["compiler"]
    require(package["channel"] == "stable" and all(len(bytes.fromhex(package[key])) == 32
            for key in ("commit", "compiler", "sha256")), "invalid kit")
    require(run["runner"] == runner(run["harness"]), "different replay harness")
    original = read(REFERENCE/"projects.json.gz")["systems"]["cases"]
    cases = run["cases"]
    require(set(cases) == set(LENGTHS), "missing system")
    checked = {key: validate_case(cases[key], key, reference) for key, reference in original.items()}
    sizes = run["scale"]
    require(sizes["compiler"] == compiler and sizes["quick"] is False, "scale compiler or scope")
    compare(read(REFERENCE/"scale.json"), sizes)
    full = sizes["scale"]["n4b_poll"]["full"]
    require(0 < full["ns"] <= 180 * 10**9 and 0 < full["peak_kib"] <= 3 << 20,
            "99-slot replay budget")
    raster = dict(read(REFERENCE/"stream.json.gz")["raster"], compiler=compiler)
    require(fingerprint(run["video"]) == fingerprint(raster), "continuous video or first difference")
    return checked


def audit(folder=HERE/"results"):
    runs = {name: read(folder/(name+".json.gz")) for name in ("old", "new")}
    a, b = runs.values()
    require(a["package"] == read(REFERENCE/"identity.json")["package"] and
            b["package"]["version"] == "1.0.1" and all(
                a["package"][k] != b["package"][k] for k in ("compiler", "commit", "sha256")),
            "expected both releases")
    checked = validate(a)
    require(checked == validate(b) and a["runner"] == b["runner"], "changed programs or harness")
    for name in LENGTHS:
        require(fingerprint(a["cases"][name]) == fingerprint(b["cases"][name]),
                name+" changed V1, inputs or artifacts")
    scale = b["scale"]["scale"]
    video = b["video"]
    return dict(old=a["package"], new=b["package"], cases=checked, steps=list(STEPS),
                limits={k: [v["largest"], v["rejected"]] for k, v in scale.items()},
                video={k: video[k] for k in ("frames", "samples", "outputs", "fault", "traces")},
                reports={n: digest((folder/(n+".json.gz")).read_bytes()) for n in runs})
