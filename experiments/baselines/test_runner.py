"""Synthetic samples for first-fault and boundary checks. No external compiler."""
import json
from types import SimpleNamespace
import unittest

from .runner import check_fault, interface

SPEC = SimpleNamespace(SOURCES=("examples/Test.xdl",), INPUTS=dict(rst=1), OUTPUTS=dict(q=8))


class Contract(unittest.TestCase):
    def setUp(self):
        self.case = interface(SPEC, [(dict(rst=1), dict(q=0), dict(q=0)),
                                     (dict(rst=0), dict(q=7), dict(q=0))])

    def test_reset_and_pin_widths(self):
        for bad in [[], [(dict(rst=0), dict(q=0), dict(q=0))],
                    [(dict(rst=1), dict(q=256), dict(q=0))],
                    [(dict(rst=1), dict(q=0), {})]]:
            with self.assertRaises(ValueError):
                interface(SPEC, bad)

    def test_first_failure_is_exact(self):
        fault = (2, "after", "q", 7, 5)
        line = json.dumps(dict(sample=1, after=dict(q=0), before=None)) + "\n"
        msg = 'Test.xdl:12:9: E_MISMATCH: sample 2 phase=after signal=q expected=7 actual=5 inputs={"rst":0}'

        def verify(code, out, err):
            return check_fault(SimpleNamespace(returncode=code, stdout=out, stderr=err),
                               ["xumi", "Test.xdl"], self.case, fault)

        self.assertEqual(verify(1, line, msg), [12, 9])
        for code, out, err in [(0, line, msg), (1, "", msg), (1, line+line, msg),
                               (1, line, msg.replace("after", "before")),
                               (1, line, msg.replace("actual=5", "actual=7")),
                               (1, line, msg.replace('"rst":0', '"rst":1')),
                               (1, line.replace('"q": 0', '"q": 8'), msg)]:
            with self.assertRaises(ValueError):
                verify(code, out, err)
