import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..contract import BASE, INITIAL, expected
from .__main__ import fault_context, image
from .live import commit, observe
from .oracle import GRAPH, cases, retirement, vectors
from . import session
from .replay import locate


class MonitorTests(unittest.TestCase):
    def test_r0_identity(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            self.assertEqual(image(work, None), INITIAL)
            wrong = work / "sum.elf"
            wrong.write_bytes(INITIAL)
            with self.assertRaisesRegex(ValueError, "wrong sum.elf"):
                image(work, wrong)

    def test_first_mismatch(self):
        before = retirement(expected()[0])
        changed = dict(before, rd_data=BASE + 1)
        record = json.dumps(dict(sample=6, before=changed, after=before))
        with self.assertRaisesRegex(ValueError, "sample 6 before rd_data"):
            observe(record, 6, before, before, "bad")
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            observe('{"sample":6,"sample":6}', 6, before, before, "bad")

    def test_fault_context(self):
        case = next(cases())
        plans = [(case, *vectors(case, {}))]
        for sample, order, mnemonic in ((5, 0, "lui"), (96, 18, "sw")):
            context = fault_context(*locate(plans, sample))
            self.assertEqual(context["order"], order)
            self.assertEqual(context["assembly"].split()[0], mnemonic)
            self.assertEqual(context["memory"], expected()[order].memory)

    def test_reject_stale_firmware_or_reuse(self):
        sum_case, _, edges, *_ = cases()
        _, expected_trace, _ = session.program(sum_case, "interpreter")
        artifacts = dict.fromkeys(session.EMIT)
        artifacts["ir"] = dict(definitions=GRAPH)
        reply = dict(ok=True, plan_reused=True, timing_rebound=False, rebuilt=[],
                     reused=list(GRAPH), top="Core32", artifacts=artifacts,
                     trace=json.loads(expected_trace))
        session.verify(reply, expected_trace, True)
        with self.assertRaisesRegex(ValueError, "reuse"):
            session.verify(dict(reply, plan_reused=False), expected_trace, True)
        with self.assertRaisesRegex(ValueError, "trace"):
            session.verify(reply, session.program(edges, "interpreter")[1], True)

    def test_commit_monitor(self):
        for case in cases():
            for c in case.commits:
                self.assertEqual(commit(c.order, retirement(c)), c)
