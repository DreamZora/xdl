from pathlib import Path
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from .__main__ import grade, replay
from .cases import HERE, TASKS, WIDTHS, vectors


class TrialTests(TestCase):
    def test_complete_matrix(self):
        self.assertEqual(TASKS, ("generate", "diagnostic", "behavior"))
        self.assertEqual(WIDTHS, (1, 4, 8, 65))
        self.assertEqual([sum(len(list(vectors(t, w))) for w in WIDTHS) for t in TASKS],
                         [420, 332, 436])
        self.assertEqual(list(vectors("behavior", 4))[2][2]["data_out"], 1)
        self.assertEqual(list(vectors("behavior", 4))[2][1]["data_out"], 2)

    def test_missing_entries_are_not_successes(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / "diagnostic.1.xdl").write_text(
                (HERE / "diagnostic.txt").read_text().split("\n", 2)[2])
            report = replay(directory, "sv")
            self.assertEqual((report["total"], report["first_pass"], report["final_pass"]), (3, 0, 0))
            self.assertEqual(report["tasks"]["generate"][0]["status"], "not_run")
            self.assertEqual([r["status"] for r in report["tasks"]["diagnostic"]],
                             ["compile", "not_run"])

    def test_distinguish_timeout_from_tool_error(self):
        source = (HERE / "behavior.txt").read_text().split("\n", 2)[2]
        for error, status in ((TimeoutExpired("vvp", 30), "timeout"),
                              (OSError("missing simulator"), "tool_error")):
            with patch(f"{grade.__module__}.write_dut", side_effect=error):
                self.assertEqual(grade("behavior", source, "sv")["status"], status)

    def test_one_feedback_uses_original_denominator(self):
        with TemporaryDirectory() as tmp, patch(f"{grade.__module__}.grade") as attempt:
            attempt.side_effect = [
                dict(status="passed", compiled=True),
                dict(status="compile", compiled=False),
                dict(status="passed", compiled=True),
                dict(status="behavior", compiled=True),
                dict(status="behavior", compiled=True),
            ]
            report = replay(Path(tmp), "sv")
            self.assertEqual((report["total"], report["compiled"], report["first_pass"],
                              report["final_pass"]), (3, 2, 1, 2))
            self.assertEqual([len(a) for a in report["tasks"].values()], [1, 2, 2])

    def test_model_errors_never_count_as_wrong_answers(self):
        source = (HERE / "answers/behavior.1.xdl").read_text()
        for error, outcome in (
            (ValueError("E_TARGET: unsupported RAM"), "unsupported"),
            (AssertionError("unexpected structure"), "tool_error"),
            (AssertionError("event 5: valid_out=0 expected=1"), "behavior"),
        ):
            with patch(f"{grade.__module__}.execute", side_effect=error):
                row = grade("behavior", source, "native")
                self.assertEqual((row["status"], row["compiled"]), (outcome, True))
