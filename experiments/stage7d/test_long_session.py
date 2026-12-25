"""Guard continuous edits, failure prefixes and the archived schedule."""

from contextlib import redirect_stdout
import csv
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import long_session as run
from . import summary_2e


class LongSession(unittest.TestCase):
    def test_engine_changes_completion_and_snapshot_but_not_observations(self):
        for i, step in enumerate(run.sequence(1)):
            snap = step.snapshot
            old, msg, trace, event = snap.inputs(step.phase)
            new, request, native, mismatch = snap.inputs(step.phase, "orc")
            self.assertEqual(new, old)
            self.assertEqual(request, msg | {"engine": "orc"})
            self.assertEqual(mismatch, event)
            if not event:
                self.assertEqual(native[-1], trace[-1] | {"engine": "orc"})
                native, trace = native[:-1], trace[:-1]
            self.assertEqual(native, trace)
            self.assertNotEqual(run.identity(i, step, old, msg)["snapshot_sha256"],
                                run.identity(i, step, new, request)["snapshot_sha256"])

    def test_snapshots_continue_across_rounds(self):
        steps = list(run.sequence(4))
        self.assertEqual(len(steps), 101)
        with TemporaryDirectory() as directory:
            work = Path(directory)
            previous, old = {}, None
            for step in steps:
                files, message, _, _ = step.snapshot.inputs(step.phase)
                self.assertNotEqual((files, message), (previous, old))
                run.apply(work, previous, files)
                self.assertEqual({p.name: p.read_text() for p in work.iterdir()}, files)
                if step.label == "delete":
                    self.assertIn("Moved.xdl", message["libs"])
                    self.assertNotIn("Moved.xdl", files)
                if step.label == "leaf":
                    self.assertEqual(step.cache(False)["reused"], ["Invert"])
                previous, old = files, message
            self.assertEqual(steps[-1].snapshot, steps[0].snapshot)

    def test_reject_stale_output_wrong_phase_and_cache(self):
        cases = {step.label: step for step in run.sequence(1)}
        for phase, actual in (("before", 0), ("after", 2)):
            step = cases[phase]
            _, _, trace, event = step.snapshot.inputs(phase)
            self.assertEqual((event["index"], event["actual"], len(trace)), (4, actual, 3))
            diagnostic = dict(code=step.outcome, event=event, message="mismatch",
                              instance="Pair", params={"W": 8},
                              primary=dict(file="Pair.xdl", line=10),
                              secondary=dict(file="run.jsonl", line=4))
            reply = dict(version=1, ok=False, trace=trace, diagnostic=diagnostic)
            run.check(step, reply, trace, event, False)
            for bad in (dict(artifacts={}), dict(trace=trace[:-1]), dict(reused=[]),
                        dict(diagnostic=diagnostic | {"event": event | {"phase": "wrong"}}),
                        dict(diagnostic=diagnostic | {"secondary": None})):
                with self.assertRaises(ValueError):
                    run.check(step, reply | bad, trace, event, False)
        step = cases["retarget"]
        reply = dict(version=1, ok=True, **step.cache(False))
        for bad in (dict(plan_reused=False), dict(timing_rebound=False), dict(reused=[])):
            with self.assertRaises(ValueError):
                run.check(step, reply | bad, [], None, False)

    def test_summary_rechecks_identity_memory_and_order(self):
        rows = []
        for i, step in enumerate(run.sequence(4)):
            files, message, _, _ = step.snapshot.inputs(step.phase)
            rows.append(dict(run.identity(i, step, files, message), response_sha256="f"*64,
                             cold_ns=100, warm_ns=25, rss_kib=30, hwm_kib=50))
        with TemporaryDirectory() as directory:
            path = Path(directory) / "long.csv"

            def validate(data):
                with path.open("w", newline="") as stream:
                    writer = csv.DictWriter(stream, run.FIELDS, lineterminator="\n")
                    writer.writeheader()
                    writer.writerows(data)
                meta = dict(rounds=4, compiler="a"*64, protocol=1, csv_sha256=run.digest(path))
                path.with_suffix(".json").write_text(json.dumps(meta))
                return run.validate(path)

            self.assertEqual(len(validate(rows)), len(rows))
            with redirect_stdout(StringIO()) as summary:
                run.summary(path)
            self.assertIn("| 全部 | 100 |", summary.getvalue())
            for mutation in (dict(first="warm"), dict(rss_kib=99), dict(hwm_kib=40),
                             dict(plan_reused="false"), dict(response_sha256="b"*64)):
                with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                    validate([*rows[:-1], rows[-1] | mutation])
            with self.assertRaises(ValueError):
                validate(rows[:-1])

    def test_repeat_includes_the_same_initial_build_and_all_first_150_edits(self):
        rows = [dict(step=i, snapshot_sha256=str(i), response_sha256=str(i))
                for i in range(1001)]
        summary_2e.compare(rows[:151], rows)
        with self.assertRaises(ValueError):
            summary_2e.compare(rows[:150], rows)
        for index, key in [(0, "snapshot_sha256"), (150, "response_sha256")]:
            alternate = rows[:151]
            alternate[index] = alternate[index] | {key: "different"}
            with self.assertRaises(ValueError):
                summary_2e.compare(alternate, rows)
