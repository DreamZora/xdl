"""Rebuild the frozen compiler and replay both binaries against the same public checkers."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from experiments.evidence import ROOT, snapshot
from experiments.evidence_output import new_report, save_report
from .compare import EXPECTED, ROLES, compare

FROZEN = "d1bfd340b15ad125eb5839a5dc7c19a94eb9c9af30af8b0e79e520d569beb5aa"
CHECKER = "b8f04b7f200c143107c438f57d84cf327f44d7a753a3f26c6f08b3200cfb8757"
BUILD = ["cargo", "build", "--locked", "--release", "--bin", "xumi"]
DRIVER = Path(__file__).with_name("run.py").resolve()


def output(*args):
    return subprocess.check_output(args, cwd=ROOT, text=True).strip()


def write(path, value):
    save_report(new_report(path), json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def checker_files():
    # Include the dependencies of Kit and the physical checkers. Do not
    # materialize old observations, even for tests with their own evidence.
    dirs = ["stage18", "stage72", "stage133bind", "stage175/native", "stage183/physical",
            "stage185/hardware", "stage191", "stage194/targets", "stage196",
            "through183/images.py", "through197/kits/models.py", "evidence.py", "evidence_output.py"]
    entries = output("git", "ls-tree", "-rz", "--name-only", CHECKER, "--",
                     *("experiments/"+d for d in dirs))
    return [path for path in entries.rstrip("\0").split("\0") if "evidence" not in Path(path).parts]


def build(root, src, report):
    if output("git", "rev-parse", "--is-shallow-repository") != "false":
        raise ValueError("full repository history required")
    head = output("git", "rev-parse", "HEAD")
    release = ROOT / "target/release"
    if (release/"revision.txt").read_text().strip() != head or head == FROZEN:
        raise ValueError("expected this job's development release, distinct from frozen")
    report.update(checker_revision=CHECKER, runner_revision=head,
                  cargo=output("cargo", "-V"), rustc=output("rustc", "-Vv"),
                  build=BUILD, python=sys.version)
    subprocess.run([*BUILD, "--target-dir", src/"target"], cwd=src, check=True)
    programs = {}
    for role, revision, exe in (("frozen", FROZEN, src/"target/release/xumi"),
                                ("development", head, release/"xumi")):
        programs[role] = dict(revision=revision, version=output(exe, "--version"),
                              executable=str(exe.resolve(strict=True)))
        report[role] = dict(revision=revision, version=programs[role]["version"])
        (root/role).mkdir()
    write(root/"programs.json", programs)


def package(root, out):
    # Keep all originals of the three audited cases, plus each prerequisite
    # report. The build trees, database checkouts and frame workspaces stay out.
    members = []
    for role in ROLES:
        folder = root / role
        if not folder.exists():
            continue
        for item in sorted(folder.iterdir()):
            if item.name in EXPECTED or item.name == "cv-window.json":
                members.append(item.relative_to(root))
            elif item.name != "xray" and item.is_dir():
                members.extend(p.relative_to(root) for p in sorted(item.glob("*.json")))
    if members:
        with new_report(out/"original.tar.xz").open("xb") as archive:
            subprocess.run(["tar", "--sort=name", "-I", "xz -2", "-cf", "-", "-C", root,
                            *members], check=True, stdout=archive)


def replay(root, tools, report):
    with snapshot(FROZEN, "Cargo.toml", "Cargo.lock", "LICENSE", "build.rs",
                  "src", "examples", "stdlib") as src, snapshot(CHECKER, *checker_files()) as inputs:
        build(root, src, report)
        gitdir = output("git", "rev-parse", "--absolute-git-dir")
        jobs = {}
        for name, tool in tools.items():
            jobs[name] = subprocess.Popen([sys.executable, "-IB", DRIVER, name, CHECKER,
                                           gitdir, root, tool], cwd=inputs)
        exits = report["exits"] = {name: job.wait() for name, job in jobs.items()}
    results = report["projects"] = {}
    for name in EXPECTED:
        results[name] = compare(root, name, report, CHECKER)
    if any(exits.values()) or not all(p["status"] == "pass" for p in results.values()):
        raise ValueError("incomplete or different hardware; see exits, projects and original.tar.xz")
    report["status"] = "pass"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("out", "xray", "mistral"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    args.out.mkdir()
    report = dict(status="failed")
    try:
        with TemporaryDirectory(prefix="xumi-frozen-") as temp:
            root = Path(temp).resolve()
            tools = dict(xc7=args.xray.resolve(strict=True), cv=args.mistral.resolve(strict=True))
            try:
                replay(root, tools, report)
            finally:
                package(root, args.out)
    except Exception as exc:
        report["failure"] = str(exc)[:1600]
        raise
    finally:
        write(args.out/"report.json", report)


if __name__ == "__main__":
    main()
