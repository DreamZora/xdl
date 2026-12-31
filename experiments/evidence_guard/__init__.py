"""Append-only check for experiment evidence. No Git configuration or hooks required."""
from pathlib import PurePosixPath
import re
import subprocess


ROOTS = ("experiments", "docs/measurements")
ARCHIVES = {"answers", "responses", "results", "archive", "evidence", "sealed", "frozen"}
# Match recorded output families, not every JSON file: many are editable XDL inputs.
REPORTS = frozenset("""
    acceptance adoption after aliases alternates analysis answers archive artifacts attempts audit
    automatic baseline before benchmark bindings boundaries bounded build builds candidate capacity
    catalog channels check checks chip cli combined compare compiler core cost costs counts
    coverage current cycles decision delivery dependencies depth device diag diagnose diagnostics
    digests edits engines environment evidence f45 failures faults final first fixed four fpga
    front frozen full gate gates global_clocks grade grades guard guards hardware hidden historical
    identity initial installation integration interpreter isolated isolation joint latency layer
    locked locks lookup main mapped mappings masking matrix measurements merge merged metrics
    migration models modified narrow native npu objects observations optimized orc order ordered
    paired partial paths performance phase physical pilot placement plain planner prefix preflight
    preview previous prewrite prior probe process production products program projects proof proofs
    prototypes provenance published python quiet rc rc1 rc2 ready rebuild receipt received recheck
    record records recovery reference regression rehearsal rejected release relocate repeat
    replacement replayed report reports reset result results retained retry rotation routed routes
    rss runs safeguards samples sampling scale seal second secondary session slots soc standalone
    storage structure summary sweep synth templates ternary time timeout times timing timings trace
    trials unified units upgrade verification verilator view views windows workspace
""".split())
# Older campaigns also used workload names as output identifiers. Scoped names avoid
# freezing similarly named inputs such as stage92/wiring/uart.json.
LEGACY = frozenset("""
    f62verify/initial independent_replay n4a/layout.json n5/inputs.json r6c/arbiter r8/board
    ram_defined release_systems
    session_trace stage110/coding stage135replay/writes.json stage140math stage161/writes.json
    stage172/repairs stage18 stage23timing stage26npu/replay.json stage31r8/legacy.json
    stage50ai/control.json stage50hold/legacy.json stage52compat stage52public/legacy.json
    stage53dsp stage72npu/inputs.json stage74/rc stage74systems stage80direct/base.json
    stage80narrow/locks stage80second/locks stage83build/rc2 stage83legacy/rc2 stage90memory/rc2
    stage92/hold/replay.json stage95/range vvp_review
""".split())
WINDOW = re.compile(r"(after|compiler|cpu|current|diag|plan|usage|window)\d+")
TRACES = {"attempts", "baseline", "before-read-merge", "drafts", "hardware", "results", "trial"}


def protected(filename):
    path = PurePosixPath(filename)
    if path.parts[:2] == ("docs", "measurements"):
        return path.suffix not in {".md", ".svg"}
    if path.parts[0] != "experiments":
        return False
    if any(part in ARCHIVES or part.endswith("_evidence") for part in path.parts[1:-1]):
        return True
    if path.suffix == ".lock":
        return bool(re.search(r"-\d+\.\d+\.\d+$", path.stem)) or str(path) in {
            "experiments/stage69/legacy.lock", "experiments/stage69/current.lock",
            "experiments/stage101/timing/sg13g2.lock",
        }
    if path.suffix == ".json":
        family = path.stem.split("-", 1)[0]
        if family in REPORTS or WINDOW.fullmatch(family):
            return True
        relative = path.relative_to("experiments")
        return str(relative) in LEGACY or any(str(folder) in LEGACY for folder in relative.parents)
    if path.suffix == ".jsonl":
        return path.stem in TRACES or path.stem.startswith("results-")
    return (path.suffix in {".gz", ".csv", ".tsv", ".log", ".sha256"} or
            path.name in {"SHA256SUMS", "critical.txt", "first.txt"})


def violations(root, base):
    """Yield (revision or pending layer, status, old path) for each offending change."""
    def git(*args, data=None):
        return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=root, input=data)

    if git("rev-parse", "--is-shallow-repository").strip() != b"false":
        raise ValueError("evidence guard requires complete Git history")
    base = git("rev-parse", "--verify", "--end-of-options", f"{base}^{{commit}}").decode().strip()
    git("merge-base", "--is-ancestor", base, "HEAD")
    options = ("-z", "--no-renames", "--diff-filter=a", "--name-status", "--", *ROOTS)
    # Compare every commit to its parents. A final tree diff misses change-then-revert
    # and changes to evidence first added after base. A rename must count as deletion.
    commits = git("rev-list", "--full-history", f"{base}..HEAD", "--", *ROOTS)
    committed = git("diff-tree", "--stdin", "-r", "-m", *options, data=commits)
    staged = git("diff", "--cached", "HEAD", *options)
    worktree = git("diff", "HEAD", *options)
    for layer, raw in (("commit", committed), ("index", staged), ("worktree", worktree)):
        fields = iter(raw.decode(errors="surrogateescape").split("\0")[:-1])
        for field in fields:
            # With --stdin, Git inserts a commit ID before each group of status/path pairs.
            if len(field) == len(base):
                layer = field
                continue
            path = next(fields)
            if protected(path):
                yield layer, field, path
