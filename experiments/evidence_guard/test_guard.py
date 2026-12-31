"""Exercise the real Git index, worktree and commit history without touching the checkout."""
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from . import protected, violations


class Guard(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, text=True).strip()

    def commit(self):
        self.git("add", ".")
        self.git("-c", "user.email=guard@example.org", "-c", "user.name=Guard",
                 "-c", "commit.gpgSign=false", "commit", "-qm", "test fixture")
        return self.git("rev-parse", "HEAD")

    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.repo = Path(work.name)
        self.git("init", "-q", "--object-format=sha256", "-b", "main")
        self.archive = self.repo / "experiments/stage60ram/results.json"
        self.archive.parent.mkdir(parents=True)
        self.archive.write_text("original")
        self.base = self.commit()

    def changes(self):
        return set(violations(self.repo, self.base))

    def test_committed_replacement_and_revert_both_remain_visible(self):
        self.archive.write_text("replacement")
        first = self.commit()
        self.archive.write_text("original")
        second = self.commit()
        self.assertEqual(self.git("diff", self.base), "")
        self.assertEqual(self.changes(), {(rev, "M", "experiments/stage60ram/results.json")
                                          for rev in (first, second)})

    def test_staged_replacement_hidden_by_worktree_restoration(self):
        self.archive.write_text("replacement")
        self.git("add", ".")
        self.archive.write_text("original")
        self.assertEqual(self.changes(), {("index", "M", "experiments/stage60ram/results.json")})

    def test_new_result_becomes_immutable_after_commit(self):
        report = self.repo / "docs/measurements/two words/复验.csv"
        report.parent.mkdir(parents=True)
        report.write_text("fresh")
        self.commit()
        self.assertFalse(self.changes())
        report.unlink()
        self.assertEqual(self.changes(), {("worktree", "D", "docs/measurements/two words/复验.csv")})

    def test_rename_is_a_loss_even_if_new_name_is_unprotected(self):
        self.archive.rename(self.repo / "copy.txt")
        rev = self.commit()
        self.assertEqual(self.changes(), {(rev, "D", "experiments/stage60ram/results.json")})

    def test_merge_cannot_discard_branch_evidence(self):
        self.git("checkout", "-qb", "side")
        item = self.archive.with_name("hardware.json")
        item.write_text("branch report")
        self.commit()
        self.git("checkout", "-q", "main")
        self.git("-c", "user.email=guard@example.org", "-c", "user.name=Guard",
                 "-c", "commit.gpgSign=false", "merge", "-q", "--no-ff", "-s", "ours", "side", "-m", "merge")
        self.assertEqual(self.changes(), {(self.git("rev-parse", "HEAD"), "D",
                                           "experiments/stage60ram/hardware.json")})

    def test_inputs_and_source_are_not_automatically_evidence(self):
        for name in ("examples/std/short.jsonl", "experiments/demo/test.py",
                     "experiments/demo/wiring.json", "experiments/demo/input.json",
                     "experiments/demo/short.jsonl", "experiments/demo/xdl.toml",
                     "experiments/stage14/xdl.lock", "examples/stage81/status.lock",
                     "docs/measurements/plot.svg"):
            self.assertFalse(protected(name), name)
        for name in ("experiments/demo/results.json.gz", "experiments/demo/rc.json",
                     "experiments/demo/evidence/run-01/title.md", "experiments/demo/evidence/run-01/wave.vcd",
                     "experiments/stage101/devices/ram-1.1.0.lock", "experiments/stage69/current.lock",
                     "experiments/stage101/timing/sg13g2.lock", "experiments/stage69/legacy.lock",
                     "experiments/demo/results-1.2.0.json", "experiments/demo/answers/v1/Top.xdl",
                     "experiments/demo/attempts.jsonl", "experiments/demo/SHA256SUMS"):
            self.assertTrue(protected(name), name)
