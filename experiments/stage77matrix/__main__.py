"""Audit a completed stage51 rebuild against the checkout and actual executables."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import tomllib

from .products import compare

CONFIGS = ("default", "legacy", "forward", "word", "combined", "jit")
LONG = {
    "rtl_path_index_is_complete_or_omitted_without_losing_edges",
    "simulation_records_and_names", "timing_sites_names_and_constraints", "probe",
    "shared_literal_is_charged_once_even_in_a_diamond", "archived_mcu_ports",
    "exported_storage_vectors", "a_pin_limit_can_precede_both_path_limits",
    "preflight_agrees_with_full_walk_at_both_limits",
    "pin_limit_is_independent_of_the_site_count_and_reports_the_actual_caller",
}
BINDING = "logical_and_bound_connections_locate_each_port_in_each_rendering"
REJECTION = "the_original_package_requires_full_product"


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def load(path):
    return json.loads(path.read_bytes())


def rust(log):
    text = log.read_text()
    totals = re.findall(r"^test result: ok\. (\d+) passed; 0 failed; (\d+) ignored;", text, re.M)
    passed = re.findall(r"^test (\S+) \.\.\. ok$", text, re.M)
    ignored = re.findall(r"^test (\S+) \.\.\. ignored", text, re.M)
    check(passed and "FAILED" not in text and "error:" not in text and
          len(passed) == sum(int(n) for n, _ in totals) and
          len(ignored) == sum(int(n) for _, n in totals), log)
    return passed, ignored


def profile(work, role):
    passed, ignored = rust(work / f"{role}-tests.log")
    extra, omitted = rust(work / f"{role}-more.log")
    check(len(ignored) == len(extra) == len(LONG) and not omitted and
          set(ignored) == set(extra) == LONG, f"{role}: long tests")
    check(BINDING in passed and (REJECTION in passed) == (role == "legacy"), f"{role}: binding")
    clippy = (work / f"{role}-clippy.log").read_text()
    check("Finished" in clippy and "error:" not in clippy and "warning:" not in clippy,
          f"{role}: clippy")
    return dict(passed=len(passed), ignored=len(ignored), rerun=len(extra), clippy="ok")


def aliases(work, features):
    expected = {k.removeprefix("experimental-") for k, value in features.items()
                if k.startswith("experimental-") and value}
    logs = {file.stem.removeprefix("alias-"): file for file in work.glob("alias-*.log")}
    check(set(logs) == expected, "missing or stale alias log")
    counts = {}
    for key, file in logs.items():
        passed, ignored = rust(file)
        check(not ignored, f"ignored alias tests for {key}")
        counts[key] = len(passed)
    return counts


def python_suite(log, compiler, revision):
    directory = Path(log.read_text().splitlines()[0])
    checkout = directory.parents[2]
    source = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=checkout, text=True).strip()
    check(source == revision and digest(checkout / "target/release/xdl") == compiler,
          "Python checkout or copied binary")
    result = load(directory / "results.json")
    modules = subprocess.check_output(
        ["git", "ls-files", "experiments/**/test*.py"], text=True).splitlines()
    planned = sorted(p[:-3].replace("/", ".") for p in modules)
    checked = []
    count = 0
    for group in result["groups"]:
        path = directory / group["log"]
        names = path.with_suffix(".txt").read_text().splitlines()
        text = path.read_text(errors="replace")
        check(len(names) == group["modules"] and group["complete"] and group["exit"] == 0 and
              group["tests"] > 0 and text.rstrip().endswith("\nOK") and
              re.findall(r"^Ran (\d+) tests? in .*$", text, re.M) == [str(group["tests"])], path)
        checked.extend(names)
        count += group["tests"]
    check(result["complete"] and result["modules"] == len(planned) and sorted(checked) == planned
          and count == result["tests"] and compiler == result["compiler"], "Python coverage")
    return dict(modules=len(planned), passed=count, compiler=compiler,
                module_list_sha256=sha256(("\n".join(planned)+"\n").encode()).hexdigest(),
                groups=[group["tests"] for group in result["groups"]])


def audit(log, cache, installed, dist):
    lines = log.read_text().splitlines()
    work = Path(lines[0])
    check(lines[-1] == f"Verified {work}", "incomplete rebuild")
    rev = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    check((work / "revision").read_text().strip() == rev, "wrong revision")
    cargo = tomllib.loads(Path("Cargo.toml").read_text())
    version = cargo["package"]["version"]
    hashes = {}
    for name in CONFIGS:
        exe = cache / name / "release/xdl"
        check(subprocess.check_output([exe, "--version"], text=True).strip() == f"xdl {version}", name)
        hashes[name] = digest(exe)
    check((work / "SHA256SUMS").read_text().splitlines() ==
          [f"{sha}  {name}/release/xdl" for name, sha in hashes.items()], "binary hashes")
    five = load(work / "5.json")
    check(five["revision"] == rev and five["status"] == "ok" and not five["partial"] and
          five["sha256"] == hashes["default"] and five["results"], "stage 5")
    view = load(work / "view.json")
    check(view["commit"] == rev and view["binaries"]["default"] == hashes["default"] and
          view["binaries"]["orc"] == hashes["jit"] and
          view["kit"] == digest(work / "xdl-linux-x86_64.tar.gz"), "stage 51")
    result = dict(revision=rev, version=version, lock=digest(Path("Cargo.lock")), hashes=hashes,
                  profiles={n: profile(work, n) for n in CONFIGS}, rerun=sorted(LONG),
                  aliases=aliases(work, cargo["features"]), acceptance=len(five["results"]),
                  python=python_suite(work / "tests.log", hashes["default"], rev),
                  trial=view["kit"], static=view["binaries"]["static"], cross=digest(work / "view.json"),
                  product=compare(cache / "default/release/xdl", cache / "legacy/release/xdl"))
    if installed:
        release = load(dist / "report.json")
        check(release["commit"] == rev and release["version"] == version and
              release["trial"] == result["trial"] == digest(dist / "trial.tar.gz") and
              release["compiler"] == result["static"] == digest(dist / "kit/xdl") and
              release["sha256"] == digest(dist / "xdl-linux-x86_64.tar.gz"), "delivery mismatch")
        result["delivery"] = release["sha256"]
        result["installed_python"] = python_suite(installed, result["static"], rev)
        check(result["python"]["passed"] == result["installed_python"]["passed"],
              "Python test count changed")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True, help="clean full checkout used for rebuild")
    parser.add_argument("--log", type=Path, required=True, help="stdout from stage51/rebuild.sh")
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--installed-log", type=Path, help="stage34 stdout using the installed xdl")
    parser.add_argument("--dist", type=Path, help="corresponding stage72 output directory")
    args = parser.parse_args()
    if bool(args.dist) != bool(args.installed_log):
        parser.error("--installed-log and --dist must be provided together")
    dist = args.dist.resolve() if args.dist else None
    log, cache = args.log.resolve(), args.cache.resolve()
    installed = args.installed_log.resolve() if args.installed_log else None
    os.chdir(args.repo)
    check(not subprocess.check_output(["git", "status", "--porcelain"]), "dirty checkout")
    print(json.dumps(audit(log, cache, installed, dist), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
