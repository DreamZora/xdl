"""Evidence checks shared by the RC2 build and the stored report tests."""
import json
from pathlib import Path

from ..stage51.kit import unique
from ..stage72 import digest, encode, require
from ..stage72mcu import check as check_mcu

ROOT = Path(__file__).resolve().parents[1]
RC1 = ROOT / "stage77/rc1"
VERSION = "1.0.0-rc.2"
MASK = "stdlib/trial/XMaskMerge.xdl"
NOTES = ("CHANGES.md", "LIBRARIES.md", "SUPPORT.md")
CHANGED = {"xdl", MASK, "manifest.json", "START.md", *NOTES}


def read(path):
    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def verify_evidence(commit, meta, release, cross, isolation):
    """Apply the pinned RC1 expectations to each independently produced package."""
    old = read(RC1 / "release.json")
    require(release["version"] == meta["version"] == VERSION
            and release["channel"] == meta["channel"] == "release-candidate"
            and release["commit"] == meta["commit"] == commit
            and release["target"] == old["target"], "wrong candidate")
    new = release["sha256"]
    prior = old["sha256"]
    require(new.keys() == prior.keys() and {k for k in prior if prior[k] != new[k]} == CHANGED,
            "unexpected release change")
    require(meta["files"] == len(new) + 1 and meta["compiler"] == new["xdl"]
            and meta["trial"] == release["trial_sha256"], "delivery metadata")
    reference = read(RC1 / "f45.json")
    expected = dict(reference, commit=commit, kit=meta["trial"],
                    manifest=cross["manifest"], binaries=cross["binaries"])
    manifest = cross["manifest"]
    require(cross == expected and manifest["commit"] == commit and manifest["version"] == VERSION
            and manifest["target"] == old["target"]
            and manifest["features"] == reference["manifest"]["features"]
            and manifest["sha256"] == {k: new[k] for k in reference["manifest"]["sha256"]}
            and cross["binaries"].keys() == reference["binaries"].keys()
            and len(set(cross["binaries"].values())) == 3
            and cross["binaries"]["static"] == new["xdl"], "F45 evidence")
    original = read(RC1 / "isolation.json")
    original["transcript"][0]["output"] = digest(f"xdl {VERSION}\n".encode())
    require(isolation == original and digest(encode(isolation)) == meta["isolation"]
            and meta["commands"] == original["per_install"]
            and meta["rejected"] == original["intentional_errors"], "isolated replay")


def verify_quick(meta, mcu, npu, fpga, short, *, version=VERSION):
    """Check the three smoke runs separately from the mandatory full-suite records."""
    require(meta["version"] == version, "wrong quick version")
    sha = meta["compiler"]
    for report in (mcu, npu, fpga):
        require(report["quick"] is True, "not a smoke test")
    for report in (mcu, npu):
        require(report["compiler_sha256"] == sha and report["static_verified"] is True
                and report["version"] == "xdl " + version, "quick compiler")
    ref = read(ROOT / "stage72mcu/candidate/results.json")["runs"]["short"]
    # The R7 check digest includes the actual compiler, including for identical traces.
    checked = check_mcu("short", short, sha, mcu["version"])
    require(set(mcu["runs"]) == {"short"}, "R7 short run")
    run = mcu["runs"]["short"]
    require(all(run[key] == ref[key] for key in ("status", "reference"))
            and run["checked_sha256"] == checked and run["report_sha256"] == digest(encode(short)),
            "R7 cache")
    require(npu["status"] == "short_only" and npu["engine"] == "interpreter"
            and npu["short"] == read(ROOT / "stage72npu/rc.json")["short"], "N4b poll")
    require(fpga["package"] == {k: meta[k] for k in ("commit", "version", "channel", "compiler", "sha256")}
            and fpga["binary"]["sha256"] == sha and fpga["binary"]["static"] is True
            and fpga["binary"]["version"] == "xdl " + version
            and fpga["short"] == dict(read(ROOT / "stage72fpga/candidate/results.json")["short"],
                                     compiler=sha), "R8 firmware")
