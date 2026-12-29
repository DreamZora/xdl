"""Verify the 1.0.1 Rust feature matrix, independently of the static kit."""
from collections import Counter
import gzip
import json
from pathlib import Path
import re
import subprocess
import tomllib

from ..stage72 import digest, encode, require
from ..stage77matrix.__main__ import BINDING, CONFIGS, LONG, REJECTION, load

HERE = Path(__file__).resolve().parent
VERSION = "1.0.1"
PREVIOUS = "5c78900b557fa213e1dec3c4bec0a216a308d4cac7022db11ce7f126471772f7"
EXTRA = [s for fmt in ("sv", "v") for s in (
    f"{fmt} 38 packed width samples passed before and after synthesis",
    f"{fmt} 36 configurations, 3746 vectors, 190 nested samples passed")]


def read(path):
    return json.loads(gzip.decompress(path.read_bytes()))


def coverage(details):
    original = read(HERE / "previous.json.gz")
    require(digest(encode(original)) == PREVIOUS, "wrong 1.0.0 baseline")
    require(details["stage5"] == original["stage5"] and len(details["stage5"]) == 52
            and details["extra"] == EXTRA, "stage5 acceptance")
    for key in ("profiles", "aliases"):
        cases = details[key]
        require(cases.keys() == original[key].keys(), key)
        for name, expected in original[key].items():
            actual = cases[name]
            require(actual == sorted(actual) and all(isinstance(s, str) and s for s in actual)
                    and not Counter(expected) - Counter(actual), f"{name} missing tests")
    for name in CONFIGS:
        passed = details["profiles"][name]
        require(BINDING in passed and (REJECTION in passed) == (name == "legacy"), "binding")
    require(details["ignored"] == details["rerun"] == {n: sorted(LONG) for n in CONFIGS},
            "long tests")


def contents(revision, path):
    return subprocess.check_output(["git", "show", f"{revision}:{path}"], cwd=HERE)


def review(report, revision, folder=HERE):
    """Tie every count, executable and source revision to the collected evidence."""
    require(re.fullmatch("[0-9a-f]{64}", revision) and report["revision"] == revision, "revision")
    details = read(folder / "details.json.gz")
    require(report["details"] == digest(encode(details)), "test evidence changed")
    coverage(details)
    cargo = tomllib.loads(contents(revision, "Cargo.toml").decode())
    require(report["version"] == cargo["package"]["version"] == VERSION
            and report["lock"] == digest(contents(revision, "Cargo.lock")), "cargo identity")
    require(details["programs"] == dict(revision=revision, version=VERSION, hashes=report["hashes"],
                                        rustc=report["rustc"]), "wrong build")
    hashes = report["hashes"]
    require(set(hashes) == set(CONFIGS) and len(set(hashes.values())) == len(CONFIGS)
            and all(re.fullmatch("[a-f0-9]{64}", h) and h != "0"*64 for h in hashes.values())
            and report["rustc"].startswith("rustc 1.99.0 "), "executable identities")
    previous = load(HERE.parent / "release/matrix.json")
    require(not set(hashes.values()) & set(previous["hashes"].values())
            and report["product"] == previous["product"], "compiler or full product")
    for name in CONFIGS:
        require(report["profiles"][name] == dict(passed=len(details["profiles"][name]), clippy="ok",
                ignored=len(LONG), rerun=len(LONG)), f"{name} inventory")
    require(report["profiles"].keys() == hashes.keys()
            and report["aliases"] == {k: len(v) for k, v in details["aliases"].items()}
            and report["acceptance"] == len(details["stage5"])
            and report["tools"] == details["tools"] and set(report["tools"]) == {"iverilog", "vvp", "yosys"}
            and all(report["tools"].values()), "incomplete matrix")
    return report
