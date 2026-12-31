"""Public contracts for exact transfer counts, sampling boundaries and the CLI."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

from xumi_tools.properties import AssertPin, Cover, Ordered, Past, Stable
from xumi_tools.properties.formal import check
from xumi_tools.verify.trials import Frame


HERE = Path(__file__).parent
XUMI = os.environ.get("XUMI_COMPILER", "target/release/xumi")
ORDER = Ordered("seq", "word", accept=("req", "ready"), deliver="ack", within=2, cancel="flush")


def samples(*rows):
    # The same observation must not count again after the edge.
    before = dict(word=0, ack=0, offer=0)
    for step, row in enumerate((dict(rst=1), *rows), 1):
        inputs = dict(rst=0, flush=0, seq=0, req=0, ready=1)
        inputs.update({key: row[key] for key in row.keys() & inputs.keys()})
        outputs = before | {key: row[key] for key in row.keys() & before.keys()}
        yield Frame(step, inputs, None if step == 1 else outputs, dict(word=99, ack=1, offer=1))


class HistoryTests(unittest.TestCase):
    def test_same_id_refill_and_ambiguous_receipt(self):
        issue = dict(req=1, seq=1)
        ack = dict(ack=1, word=1)
        report = ORDER.check(samples(issue, issue | ack, ack))
        self.assertEqual(report, dict(first=None, accepted=2, delivered=2,
                                      cancelled=0, peak=1, pending=[], status="sampled"))
        # Same ID is not permission to merge two accepted transactions into one.
        report = ORDER.check(samples(issue, issue, ack, {}))
        self.assertEqual(report["pending"], [1])
        self.assertEqual(report["first"], dict(phase="before", sample=5, triggered_at=3,
                                              expected=1, actual=None, signal="word", reason="deadline"))
        self.assertEqual(ORDER.check(samples(issue, ack, ack))["first"]["reason"], "unexpected")
        self.assertIsNone(ORDER.check(samples(issue | ack))["first"]["expected"])

    def test_cancel_beats_deadline_and_disables_acceptance(self):
        for control in ("flush", "rst"):
            report = ORDER.check(samples(dict(req=1, seq=15), {}, {control: 1, "ack": 1, "req": 1}))
            self.assertEqual(report, dict(first=None, accepted=1, delivered=0, cancelled=1,
                                          peak=1, pending=[], status="unobserved"))
        self.assertEqual(ORDER.check(samples(dict(req=1, ready=0)))["status"], "not_triggered")

    def test_history_excludes_reset_and_checks_overlapping_triggers(self):
        start, nxt, end = dict(req=1, seq=1), dict(req=1, seq=8), dict(word=1)
        tied = Past("seq", "word", 2, trigger="req", cancel="flush")
        self.assertEqual(tied.check(samples(start, nxt, end))["pending"], [3])
        self.assertEqual(tied.check(samples(start, nxt, end, {}))["first"]["expected"], 8)
        self.assertEqual(tied.check(samples(start, nxt, dict(flush=1)))["cancelled"], 2)
        search = Past("seq", "word", 2)
        self.assertEqual(search.check(samples(start, nxt))["status"], "unobserved")
        self.assertEqual(search.check(samples(start, nxt, end))["status"], "sampled")

    def test_stall_includes_valid_and_all_fields_at_release(self):
        hold = Stable("offer", "ready", ("word", "seq"), cancel="flush")
        start = dict(offer=1, word=3, seq=9, ready=0)
        resume = start | dict(ready=1)
        for pin, value in (("offer", 0), ("word", 4), ("seq", 2)):
            first = hold.check(samples(start, resume | {pin: value}))["first"]
            self.assertEqual((first["signal"], first["sample"], first["actual"]), (pin, 3, value))
        self.assertEqual(hold.check(samples(start, resume))["status"], "sampled")
        self.assertEqual(hold.check(samples(start, dict(flush=1)))["status"], "unobserved")
        self.assertEqual(Cover(("offer", "ready")).check(samples(start, resume))["first_hit"], 3)

    def test_same_edge_assertion_cancellation_and_coverage(self):
        test = AssertPin("word", equals=3, trigger=("offer", "ready"), cancel="flush")
        self.assertEqual(test.check(samples(dict(offer=1, flush=1)))["status"], "not_triggered")
        self.assertEqual(test.check(samples(dict(offer=1, word=3)))["status"], "sampled")
        for value in (True, -1):
            with self.assertRaises(ValueError):
                AssertPin("word", equals=value)

    def test_invalid_bound_or_predicate(self):
        for bound in (0, -1, True):
            with self.assertRaises(ValueError):
                Past("a", "b", cycles=bound)
        with self.assertRaises(ValueError):
            Stable("a", "b", ())
        with self.assertRaisesRegex(ValueError, "formal"):
            check([], ORDER)


@unittest.skipUnless(shutil.which(XUMI), "build xumi first")
class CliTests(unittest.TestCase):
    def execute(self, code, *args):
        command = [sys.executable, "-m", "xumi_tools", "properties",
                   HERE / "cases/dispatch.xum", "--compiler", XUMI, *args]
        result = subprocess.run(command, text=True, capture_output=True, timeout=60)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def test_sampled_order_cover_and_no_opportunity(self):
        sim = ["--sim", HERE / "tickets.jsonl"]
        order = ["--ordered", "issue_id", "retire_id", "--accept", "issue", "accepted",
                 "--deliver", "offered", "grant", "--cancel", "clear"]
        report = self.execute(0, *order, *sim)
        self.assertEqual((report["accepted"], report["delivered"], report["peak"]), (2, 2, 2))
        result = self.execute(1, *order, "--within", "1", *sim)
        self.assertEqual((result["first"]["reason"], result["first"]["sample"]), ("deadline", 3))
        self.assertEqual(result["trace"]["rows"][0]["path"], "dispatch.retire_id")
        self.assertEqual(self.execute(3, "--cover", "retired", "accepted", *sim)["status"], "not_triggered")
        self.assertEqual(self.execute(0, "--cover", "retired", *sim)["hits"], 2)
        hold = self.execute(0, "--stable", "offered", "grant", "retire_id", *sim)
        self.assertEqual(hold["checked"], 1)

    @unittest.skipUnless(shutil.which("yosys"), "needs Yosys")
    def test_assert_and_replay_each_hardware_target(self):
        for fmt in ("sv", "v", "rtlil", "gates"):
            ok = self.execute(0, "--assert", "retire_id", "--equals", "0",
                              "--trigger", "clear", "--formal", fmt)
            self.assertEqual(ok["status"], "proved")
            failed = self.execute(1, "--assert", "retired", "--trigger", "accepted", "--formal", fmt)
            first = failed["replay"]["first"]
            self.assertEqual((first["sample"], first["actual"], first["expected"]),
                             (len(failed["inputs"]), 0, 1))

    def test_same_edge_assertion(self):
        sim = ["--sim", HERE / "tickets.jsonl"]
        ok = self.execute(0, "--assert", "retired", "--trigger", "offered", "--trigger", "grant", *sim)
        self.assertEqual(ok["checked"], 2)
        failed = self.execute(1, "--assert", "retire_id", "--equals", "3", "--trigger", "retired", *sim)
        self.assertEqual(failed["first"], dict(phase="before", sample=5, triggered_at=5, reason="assert",
                                                signal="retire_id", expected=3, actual=9))

    def test_invalid_bindings_and_options_never_become_success(self):
        for args in [("--ordered", "issue_id", "retire_id", "--accept", "accepted"),
                     ("--cover", "retire_id"), ("--past", "grant", "retire_id"),
                     ("--assert", "retire_id", "--equals", "16"), ("--cover", "grant", "--equals", "0"),
                     ("--cover", "clk"), ("--cover", "missing"), ("--past", "rst", "accepted"),
                     ("--stable", "offered", "grant", "retire_id", "--within", "1")]:
            self.assertEqual(self.execute(2, "--sim", HERE / "tickets.jsonl", *args)["status"], "error")
        self.assertEqual(self.execute(2, "--probe", "dispatch.rp", "--formal", "v")["status"], "error")
