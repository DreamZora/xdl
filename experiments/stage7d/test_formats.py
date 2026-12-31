"""Check provenance, dialect switches and the first bad pin in a packed observation."""

import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from . import check_formats as formats


class Formats(unittest.TestCase):
    def test_source_removal_preserves_all_non_comment_bytes(self):
        plain = b"module X(\n  input a\n);\nendmodule\n"
        annotated = b"module X(  // xumi:path/X.xum:1:8\n  input a  // xumi:2:7\n);\nendmodule\n"
        self.assertEqual(formats.without_comments(annotated), plain)
        for data in (plain, annotated + plain, annotated.replace(b":1:8", b":0:8")):
            with self.assertRaises(ValueError):
                formats.without_comments(data)

    def test_switch_requires_same_definition_inventory(self):
        case = formats.workloads()[0]
        artifacts = dict(sv="SV", v="V", ir={"bits": 1}, signature={}, timing={"sta": "not_run"})
        row = dict(top=case.top, ok=True, artifacts=artifacts, rebuilt=[], reused=[case.top])
        first = row | dict(rebuilt=[case.top], reused=[])

        def check(second):
            responses = b"\n".join(json.dumps(r).encode() for r in (first, second, row, row, row, row, row))
            with patch.object(formats, "invoke", return_value=responses):
                return formats.warm_exports(None, "xumi", case)

        self.assertEqual(list(check(row).values()),
                         [b"SV", b"V", b"SV", b"V", '{"bits":1}', '{}', '{"sta":"not_run"}'])
        for change in (dict(rebuilt=[case.top]), dict(reused=[]), dict(top="Wrong")):
            with self.assertRaises(ValueError):
                check(row | change)

    def test_first_failure_distinguishes_phase_and_signal(self):
        case = SimpleNamespace(outputs={"ready": 1, "data": 2})
        expected = b"000101\n111001\n"
        for second, fault in ((b"1x1000", "before data expected=11 actual=x1"),
                              (b"111101", "after ready expected=0 actual=1")):
            self.assertEqual(formats.first_difference(case, expected, b"000101\n" + second),
                             f"sample 2 {fault}")
        self.assertIsNone(formats.first_difference(case, expected, b"000101\nend 1\n"))
