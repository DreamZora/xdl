"""Trace the working-tree evidence actually opened by historical tests."""
from functools import cache
from io import StringIO
import os
from pathlib import Path
import subprocess
import sys
import unittest
from tempfile import TemporaryDirectory

from experiments.holdout import RECORDED

ROOT = Path(__file__).resolve().parents[2]
DATA = (".json", ".jsonl", ".csv", ".tsv", ".gz", ".log", ".toml", ".lock")
SUITES = {"test_archive.py", "test_results.py", "test_evidence.py", "test_report.py"}


def git(*args):
    return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=ROOT,
                                   text=True).splitlines()


@cache
def changed_since(anchor):
    """Compare to the last recorded consumer, never to a timestamp or stage number."""
    commits = git("log", "-1", "--format=%H", "--", anchor)
    if not commits:
        raise SystemExit(f"cannot date uncommitted evidence: {anchor}")
    revision, = commits
    paths = git("diff", "--no-renames", "--name-only", "--diff-filter=MTD",
                revision, "--", "experiments")
    return revision, set(paths)


def drift(test, reads):
    """One finding per module/input, even if several local archives expose it."""
    scope = "/".join(test.split("/")[:2]) + "/"
    local = sorted((p for p in reads if p.startswith(scope) and p.endswith((".json", ".gz"))),
                   key=lambda p: (not p.endswith("/results.json"), p))
    external = sorted(p for p in reads if not p.startswith(scope))
    findings = []
    for source in external:
        for anchor in local or [test]:
            revision, changed = changed_since(anchor)
            if source in changed:
                findings.append((source, anchor, revision))
                break
    return external, findings


def audit_archive(modules):
    # The original auditor needs Git history for both snapshots and read tracing.
    with TemporaryDirectory(prefix="xumi-audit-") as folder:
        subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", ROOT, folder], check=True)
        subprocess.run(["git", "checkout", "-q", "--detach", RECORDED], cwd=folder, check=True)
        print(f"Historical inputs and tests at {RECORDED}", flush=True)
        return subprocess.run([sys.executable, "-B", "-m", "experiments.evidence_audit", *modules],
                              cwd=folder, env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"}).returncode


def run(modules):
    if git("rev-parse", "--is-shallow-repository") != ["false"]:
        raise SystemExit("evidence audit requires complete Git history")
    tracked = set(git("ls-files", "--", "experiments"))
    data = {str(ROOT / p): p for p in tracked if p.endswith(DATA)}
    tests = {p[:-3].replace("/", "."): p for p in sorted(tracked)
             if Path(p).name.startswith("test") and p.endswith(".py")}
    if not modules:
        modules = [name for name, p in tests.items() if Path(p).name in SUITES]
    unknown = set(modules) - tests.keys()
    if unknown or not modules:
        raise SystemExit(f"expected tracked experiment test modules, got {sorted(unknown)}")

    pinned = set(Path(__file__).with_name("pre_xumi.txt").read_text().splitlines())
    archive = [name for name in modules if name in pinned]
    modules = [name for name in modules if name not in pinned]
    historical = audit_archive(archive) if archive else 0
    if not modules:
        return historical

    reads = set()

    def capture(event, args):
        if event != "open":
            return
        path, _, flags = args
        if isinstance(path, bytes):
            path = os.fsdecode(path)
        if isinstance(path, str) and path.endswith(DATA) and not flags & os.O_WRONLY:
            key = data.get(os.path.abspath(path))
            if key:
                reads.add(key)

    # Include module imports and setUpClass as well as individual test methods.
    sys.addaudithook(capture)
    targets = set()
    cases = skipped = failures = edges = stale = 0
    for module in modules:
        reads.clear()
        suite = unittest.defaultTestLoader.loadTestsFromName(module)
        log = StringIO()
        result = unittest.TextTestRunner(stream=log).run(suite)
        cases += result.testsRun
        skipped += len(result.skipped)
        if not result.wasSuccessful() or not result.testsRun:
            failures += 1
            print(module, log.getvalue(), file=sys.stderr)
        for case, reason in result.skipped:
            print(f"{case}: skipped: {reason}", file=sys.stderr)
        external, findings = drift(tests[module], reads)
        targets.update(external)
        edges += len(external)
        stale += len(findings)
        for source, anchor, revision in findings:
            print(f"{module}: {source} changed since {anchor} at {revision}")

    print(f"{len(modules)} modules, {cases} tests, {skipped} skipped, {failures} failed modules; "
          f"cross-directory reads: {edges}, files: {len(targets)}, drift candidates: {stale}")
    return int(bool(historical or failures or skipped or stale))


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
