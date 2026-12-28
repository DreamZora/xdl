"""Check the RC package directly and archive the differences from stage 75."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from ..rtl_map.audit import require
from ..stage7d.measure import digest, version
from . import HERE, check_catalog
from .__main__ import kit
from .recheck import ALL, verify, versions

RC = "1.0.0-rc.1"


def encoded(data):
    return (json.dumps(data, sort_keys=True, indent=2)+"\n").encode()


def validate(receipt):
    """Recover the exact archived report, allowing only two candidate stamps and versions."""
    prior = HERE / "results.json"
    preview = json.loads(prior.read_bytes())
    require(receipt["preview"] == digest(prior), "changed stage 75 reference")
    require(receipt["version"] == RC, "wrong candidate version")
    require(receipt["libraries"] == digest(HERE.parent / "stage72/LIBRARIES.md"), "changed support note")
    require(receipt["example"] == dict(checked=10, samples=10, engine="interpreter", status="ok"),
            "example replay changed")
    require(receipt["programs"]["baseline"] == preview["programs"]["baseline"], "wrong baseline")
    require(set(receipt["programs"]) == set(preview["programs"]), "wrong compiler set")
    preview.update(programs=receipt["programs"], versions=versions(RC))
    require(sha256(encoded(preview)).hexdigest() == receipt["report"], "candidate result differs")


def collect(compiler, orc, package, run):
    root = compiler.parent
    meta = json.loads((root / "release.json").read_bytes())
    require(meta["channel"] == "release-candidate", "wrong release channel")
    hashes = meta["sha256"]
    for name in ("xdl", "LIBRARIES.md", "examples/std/StoredFifo.xdl", "examples/std/StoredFifo.jsonl"):
        require(digest(root / name) == hashes[name], name)
    result = json.loads((run / "results.json").read_bytes())
    for key, binary in (("compiler", compiler), ("orc", orc)):
        require(digest(binary) == result["programs"][key] and version(binary, "--version") == "xdl "+RC,
                f"wrong {key}")
    require(digest(compiler) == hashes["xdl"] and kit(compiler) == result["public"]["kit"],
            "changed library sources")
    require(check_catalog(compiler, root) == result["public"]["signatures"], "changed delivered signatures")
    process = subprocess.run([compiler, "examples/std/StoredFifo.xdl", "--library-root", "stdlib",
                              "--sim", "examples/std/StoredFifo.jsonl"], cwd=root, capture_output=True,
                             check=True, timeout=15)
    lines = process.stdout.splitlines()
    require(len(lines) == 11 and not process.stderr, "incomplete example")
    require(set(result["suites"]) == set(ALL), "incomplete suites")
    for suite in ALL:
        path = run / ("stage62flow/results.json" if suite == "stage62flow" else suite+".json")
        actual = verify(suite, json.loads(path.read_bytes()), result["programs"], RC)
        require(actual == result["suites"][suite], f"inconsistent {suite}")
    package_hash = digest(package)
    delivery = json.loads((root.parent / "report.json").read_bytes())
    require(delivery["sha256"] == package_hash and delivery["commit"] == meta["commit"]
            and delivery["version"] == RC and delivery["compiler"] == hashes["xdl"],
            "different package or compiler")
    record = dict(version=RC, commit=meta["commit"], package=package_hash, libraries=hashes["LIBRARIES.md"],
                  example=json.loads(lines[-1]), preview=digest(HERE/"results.json"),
                  report=digest(run/"results.json"), programs=result["programs"])
    validate(record)
    return record


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("compiler", "orc", "package", "run"):
        cli.add_argument("--"+key, type=Path, required=True)
    args = cli.parse_args()
    record = collect(*(p.resolve(strict=True) for p in (args.compiler, args.orc, args.package, args.run)))
    print(encoded(record).decode(), end="")


if __name__ == "__main__":
    main()
