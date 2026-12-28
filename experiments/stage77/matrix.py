"""Check matrix evidence before joining it with independently generated reports."""
from fnmatch import fnmatchcase
import json
from pathlib import Path
import re
import subprocess

from ..stage18.source import cargo, contents
from ..stage72 import digest, require

ARCHIVE = Path(__file__).with_name("rc1")


def inventory(commit, manifest, baseline):
    """Resolve *new* candidates in Git. The published rc.1 set remains offline."""
    require(re.fullmatch("[0-9a-f]{64}", commit), "candidate commit")
    config = cargo(commit)
    features = config["features"]
    require(manifest["version"] == config["package"]["version"] and
            manifest["features"] == features["default"] and
            manifest["lock_sha256"] == digest(contents(commit, "Cargo.lock")), "F45 source")
    aliases = {key.removeprefix("experimental-") for key, value in features.items()
               if key.startswith("experimental-") and value}
    paths = subprocess.check_output(
        ["git", "ls-tree", "-rz", "--name-only", commit, "--", "experiments"], text=True)
    modules = sorted(p[:-3].replace("/", ".") for p in paths.split("\0")
                     if fnmatchcase(p, "experiments/**/test*.py"))
    product = {path: digest(contents(commit, path)) for path in baseline["product"]["sources"]}
    return aliases, len(modules), digest(("\n".join(modules)+"\n").encode()), product


def count(value, minimum=1):
    return type(value) is int and value >= minimum


def check_matrix(meta, cross, matrix, *, f45=None):
    """Use the external F45 bytes, or the recorded receipt for an offline rc.1 check."""
    record = json.loads((ARCHIVE / "unified.json").read_bytes())
    pinned = (ARCHIVE.parent.parent / "stage77matrix/results.json").read_bytes()
    receipt = (ARCHIVE / "f45.json").read_bytes()
    require(digest(pinned) == record["reports"]["matrix"] and
            digest(receipt) == record["reports"]["f45"], "archived evidence")
    try:
        validate(meta, cross, matrix, receipt if f45 is None else f45,
                 record, json.loads(pinned), json.loads(receipt))
    except (KeyError, TypeError, AttributeError, subprocess.CalledProcessError) as exc:
        raise ValueError(f"incomplete matrix or F45 evidence: {exc}") from exc


def validate(meta, cross, matrix, raw, record, baseline, reference):
    require(matrix.keys() == baseline.keys() and matrix["revision"] == meta["commit"]
            and matrix["version"] == meta["version"] and matrix["static"] == meta["compiler"]
            and matrix["delivery"] == meta["sha256"] and matrix["trial"] == meta["trial"]
            and matrix["cross"] == cross == digest(raw), "matrix identity")
    proof = json.loads(raw)
    manifest = proof["manifest"]
    hashes = matrix["hashes"]
    profiles = matrix["profiles"]
    require(profiles.keys() == hashes.keys() == baseline["profiles"].keys()
            and all(re.fullmatch("[0-9a-f]{64}", h) and h != "0"*64 for h in hashes.values()),
            "build identities")
    require(not any(proof.get(k) for k in ("quick", "partial", "preflight"))
            and proof["commit"] == manifest["commit"] == meta["commit"]
            and manifest["version"] == meta["version"] and proof["kit"] == meta["trial"]
            and proof["binaries"] == dict(static=meta["compiler"], default=hashes["default"],
                                          orc=hashes["jit"])
            and manifest["sha256"]["xdl"] == meta["compiler"]
            and manifest["lock_sha256"] == matrix["lock"]
            and proof["summaries"] == reference["summaries"]
            and proof["hardware"] == reference["hardware"], "F45 matrix or coverage")

    archived = meta["commit"] == record["package"]["commit"]
    if archived:
        require(meta == record["package"] and cross == record["reports"]["f45"], "F45 archive")
        aliases = baseline["aliases"].keys()
        modules = baseline["python"]["modules"]
        module_hash = baseline["python"]["module_list_sha256"]
        sources = baseline["product"]["sources"]
    else:
        aliases, modules, module_hash, sources = inventory(meta["commit"], manifest, baseline)
    require(matrix["aliases"].keys() == aliases and all(
        count(total, baseline["aliases"].get(name, 1)) for name, total in matrix["aliases"].items())
        and count(matrix["acceptance"], baseline["acceptance"]), "feature checks")
    require(matrix["product"] == dict(baseline["product"], sources=sources), "product evidence")
    rerun = matrix["rerun"]
    require(isinstance(rerun, list) and all(isinstance(t, str) and t for t in rerun)
            and len(set(rerun)) == len(rerun) and set(rerun).issuperset(baseline["rerun"]),
            "long tests inventory")
    for name, row in profiles.items():
        require(row.keys() == baseline["profiles"][name].keys()
                and count(row["passed"], baseline["profiles"][name]["passed"])
                and row["rerun"] == row["ignored"] == len(rerun) and row["clippy"] == "ok",
                f"{name}: missing long tests or clippy")
    for name, exe in (("python", hashes["default"]), ("installed_python", meta["compiler"])):
        suite = matrix[name]
        groups = suite["groups"]
        require(suite.keys() == baseline[name].keys()
                and suite["compiler"] == exe and suite["modules"] == modules
                and suite["module_list_sha256"] == module_hash
                and isinstance(groups, list) and groups and all(count(n) for n in groups)
                and count(suite["passed"], baseline[name]["passed"]) and sum(groups) == suite["passed"],
                f"{name}: Python coverage")
    require(matrix["python"]["groups"] == matrix["installed_python"]["groups"], "Python groups")
    # The published historical result is immutable. Counts in later releases may increase.
    if archived:
        require(matrix == baseline, "changed rc.1 matrix")
