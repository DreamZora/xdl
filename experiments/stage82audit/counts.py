"""Count full graph evaluations with profile-replay, without using its timings."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..stage74 import digest
from ..stage74.report import require
from ..stage82events import BASE, HERE as EVENTS
from ..stage82events.inputs import prepare
from . import REV

ACCESSOR = """
impl EventInterpreter<'_> {
    pub fn settle_count(&self) -> usize { self.circuit.profile.settles }
}
"""


def build(folder, rev):
    folder.mkdir()
    raw = subprocess.check_output(["git", "archive", rev, "src", "Cargo.toml", "Cargo.lock",
                                   "build.rs", "examples"])
    subprocess.run(["tar", "xf", "-"], input=raw, cwd=folder, check=True)
    with (folder/"src/sim/events.rs").open("a") as source:
        source.write(ACCESSOR)
    text = (EVENTS/"stage82.rs").read_text()
    key = '"events":rows.len()'
    require(text.count(key) == 1, "unexpected harness")
    (folder/"examples/counts.rs").write_text(text.replace(key, '"passes":sim.settle_count(), '+key))
    subprocess.run(["cargo", "build", "--locked", "--features", "profile-replay", "--release",
                    "--example", "counts", "--target-dir", "target", "-j4"], cwd=folder, check=True)
    return folder/"target/release/examples/counts"


def check(result):
    require([result[k]["rev"] for k in ("base", "candidate")] == [BASE, REV], "wrong revisions")
    with TemporaryDirectory() as tmp:
        cases = prepare(Path(tmp))
    for role in ("base", "candidate"):
        require(set(result[role]["traces"]) == set(cases), "missing workload")
    for name, case in cases.items():
        pre = case["events"]
        saved = case["stable_inputs"]
        for role, starts in (("base", pre), ("candidate", pre-saved)):
            row = result[role]["traces"][name]
            require(row["events"] == pre and row["checked"] == pre*len(case["outputs"])
                    and row["first_error"] == case["fault"] and row["stimulus"] == case["files"]["good"],
                    "incomplete replay")
            require(starts <= row["passes"] <= starts+pre, "impossible graph traversal count")
        a, b = (result[k]["traces"][name]["passes"] for k in ("base", "candidate"))
        require(a-b >= saved, "unexpected extra evaluation")


def count(work):
    cases = prepare(work)
    result = {}
    for role, revision in (("base", BASE), ("candidate", REV)):
        exe = build(work/role, revision)
        result[role] = dict(rev=revision, binary=digest(exe), traces={})
        for name in cases:
            row = json.loads(subprocess.check_output([exe, "good"], cwd=work/name))
            failure = subprocess.run([exe, "bad"], cwd=work/name, capture_output=True)
            require(failure.returncode == 1 and not failure.stdout, "expected injected fault")
            data = {k: row[k] for k in ("passes", "checked", "events")}
            result[role]["traces"][name] = dict(**data, first_error=failure.stderr.decode(),
                                               stimulus=digest(work/name/"good"))
    check(result)
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    folder = cli.parse_args().out.resolve()
    folder.mkdir(parents=True)
    print(json.dumps(count(folder), indent=2, sort_keys=True))
