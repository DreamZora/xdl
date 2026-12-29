"""Cross-check the two installations and the two Python suites for the patch release."""
import json
from pathlib import Path
import re
import subprocess

from ..patchkit import PACKAGE, VERSION, verify
from ..stage72 import digest, encode, require
from ..stage83systems import read

HERE = Path(__file__).resolve().parent
REV = "1957cad31394064f90c2968fe8abe0d636b05ca2d76ca396f3c9989ef9bdbd69"
COMPILER = "a6eafa8abd91c293bc47568f4f3124fe3b624c3bc5cbc20b98e69a73cff69d34"
ISOLATION = "8f96cedbb6168139ffd4f7e6f2c07c4970ee283bdae21e6e5a3bc4fb6f6cf4e1"


def checkout(path):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=path)
    require(git("rev-parse", "HEAD").decode().strip() == REV and
            not git("status", "--porcelain"), "wrong test revision or dirty checkout")


def installation(report, isolation):
    require(report["commit"] == REV and report["version"] == VERSION and
            report["channel"] == "stable" and report["files"] == 37 and
            report["compiler"] == COMPILER, "wrong installation")
    rows = isolation["transcript"]
    require(isolation["packages"] == 2 and report["commands"] == isolation["per_install"] == len(rows) == 92
            and report["rejected"] == isolation["intentional_errors"] == sum(r["exit"] for r in rows) == 33
            and all(r["exit"] == int(r["expected"] is not None) for r in rows)
            and digest(encode(isolation)) == report["isolation"] == ISOLATION, "isolation coverage")


def pair(work):
    first, second = (work / name for name in ("one", "two"))
    kits = [p / "dist" for p in (first, second)]
    for checkout_dir in (first, second):
        checkout(checkout_dir / "tree")
    for path in (PACKAGE, "kit/xdl", "report.json", "isolation.json", "SHA256SUMS"):
        left, right = [p / path for p in kits]
        require(not left.samefile(right) and left.read_bytes() == right.read_bytes(), path)
    report = read(kits[0] / "report.json")
    isolation = read(kits[0] / "isolation.json")
    installation(report, isolation)
    for dist in kits:
        files = verify((dist / PACKAGE).read_bytes(), report["sha256"], REV)
        require(digest(files["xdl"]) == report["compiler"] and
                all(data == (dist / "kit" / name).read_bytes() for name, data in files.items()),
                "incorrect installed compiler or library")
    return dict(package=report, isolation=isolation)


def modules():
    names = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", REV, "--", "experiments"],
                                    text=True, cwd=HERE.parents[1]).splitlines()
    return sorted(p[:-3].replace("/", ".") for p in names if re.fullmatch(r"experiments/.*/test[^/]*\.py", p))


def suite(work, key, sha):
    root = work / ("py-" + key)
    checkout(root)
    log = (work / (key + "-python.log")).read_text().splitlines()
    folder = Path(log[0]).resolve()
    require(folder.parent == root.resolve() / "target/stage34" and len(log) == 2, "different test run")
    result = read(folder / "results.json")
    require(result == json.loads(log[1]) and result["complete"] and
            result["compiler"] == digest((root / "target/release/xdl").read_bytes()) == sha,
            "wrong test compiler")
    expected = modules()
    names = []
    for i, group in enumerate(result["groups"]):
        log = folder / group["log"]
        parts = log.with_suffix(".txt").read_text().splitlines()
        content = log.read_text()
        require(parts == expected[i::6] and group["complete"] and group["exit"] == 0 and
                group["modules"] == len(parts) and group["tests"] > 0 and
                re.findall(r"^Ran (\d+) tests? in .*$", content, re.M) == [str(group["tests"])]
                and content.rstrip().endswith("\nOK"), "test skips, omission or failure")
        names.extend(parts)
    require(sorted(names) == expected and len(result["groups"]) == 6 and
            result["modules"] == len(expected) and sum(r["tests"] for r in result["groups"]) == result["tests"],
            "Python coverage")
    return result


def record(work, default):
    build = pair(work)
    py = {k: suite(work, k, exe) for k, exe in (("default", default), ("static", COMPILER))}
    require(py["static"] == dict(py["default"], compiler=COMPILER), "changed test inventory")
    return dict(**build, python=py, modules=digest(encode(modules())))
