import json
from types import SimpleNamespace
import unittest

from .oracle import TOP, schedule
from .runner import check, check_diagnostic, decode, trace, validate_inputs, vectors


class RunnerTests(unittest.TestCase):
    def test_smoke_fixture_is_checked_at_both_phases(self):
        validate_inputs()
        first = schedule("first", 3)
        self.assertEqual(TOP.with_name("short.jsonl").read_text(), vectors(first, checks=True))
        self.assertEqual([json.loads(s) for s in vectors(first).splitlines()],
                         [dict(inputs=i) for i in first.inputs])

    def test_reject_wrong_edge_unknown_or_missing_completion(self):
        line = '{"sample":1,"before":null,"after":{"ready_in":1,"tx":1}}'
        completion = '{"samples":1,"engine":"interpreter","status":"ok","checked":0}'
        self.assertEqual(trace(line+"\n"+completion, 1), [(None, None, 1, 1)])
        for bad in (line, line+"\n"+completion.replace(":0", ":1"),
                    line.replace("null", "{}")+"\n"+completion,
                    line.replace('"tx":1', '"tx":1,"tx":1')+"\n"+completion):
            with self.assertRaises(ValueError):
                trace(bad, 1)
        for val in ("true", "null", "1.0", "2"):
            with self.assertRaises(ValueError):
                decode([line.replace('"tx":1', f'"tx":{val}')])
        with self.assertRaises(ValueError):
            decode([line, line])

    def test_fault_requires_the_first_failure_at_the_right_position(self):
        case = schedule("fault", 3)
        rows = case.expected.copy()
        with self.assertRaisesRegex(ValueError, "escaped"):
            check(case, rows)
        rows[31] = (*rows[31][:3], 0)
        self.assertIn("frame=1 bit=stop tick=3/3", check(case, rows)["first_error"])
        rows[30] = (*rows[30][:3], 0)
        with self.assertRaisesRegex(ValueError, "sample=31"):
            check(case, rows)

    def test_compiler_must_locate_the_driver_and_print_only_the_good_prefix(self):
        case = schedule("fault", 3)
        rows = [dict(sample=i, before=None if i == 1 else dict(ready_in=a, tx=b),
                     after=dict(ready_in=c, tx=d))
                for i, (a, b, c, d) in enumerate(case.expected[:31], 1)]
        result = SimpleNamespace(returncode=1, stdout="\n".join(map(json.dumps, rows)),
                                 stderr="UartTx.xdl:1:12: E_MISMATCH: sample 32 phase=after "
                                 'signal=tx expected=1 actual=0 inputs={"rst":0,"valid_in":0,"data_in":0}')
        self.assertEqual(check_diagnostic(case, "drive tx = line", result), "UartTx.xdl:1:12")
        with self.assertRaises(ValueError):
            check_diagnostic(case, "\ndrive tx = line", result)
        result.stdout = result.stdout.splitlines()[0]
        with self.assertRaises(ValueError):
            check_diagnostic(case, "drive tx = line", result)
