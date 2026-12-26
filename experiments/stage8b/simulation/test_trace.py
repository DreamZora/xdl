import json
import unittest

from ..storage.oracle import Case, word
from .trace import compare, implicit, project, stimuli


class Trace(unittest.TestCase):
    def setUp(self):
        self.rows = Case("read_new", 8, 3).rows()[:3]
        self.outputs = dict(q=8)

    def trace(self, detailed=True):
        records = []
        for row in self.rows:
            for phase in ("before", "after"):
                pins = row[phase] or dict(q=word(0, 0))
                after = pins if detailed else project(pins, self.outputs)
                records.append(json.dumps(dict(event=len(records)+1, after=after)))
        records.append(json.dumps(dict(events=len(records), checked=0,
                                       status="ok", engine="interpreter")))
        return "\n".join(records)

    def test_clocks(self):
        for fall in (True, False):
            events = [json.loads(line) for line in stimuli(self.rows, fall).splitlines()]
            for j, event in enumerate(events):
                clk = j % 2 ^ int(fall)
                self.assertEqual(event, dict(inputs=dict(self.rows[j//2]["inputs"], clk=clk)))

    def test_partial_bits_and_default_null(self):
        for detailed in (True, False):
            self.assertIsNone(compare(self.rows, self.outputs, self.trace(detailed), detailed))
        self.assertIn('"q": null', self.trace(False))
        altered = self.trace().replace('"known": 85', '"known": 255')
        self.assertEqual(compare(self.rows, self.outputs, altered),
                         (3, "after", "q", "x1x1x1x1", "01010101"))
        erased = self.trace(False).replace("null", "0")
        self.assertEqual(compare(self.rows, self.outputs, erased, False), (2, "after", "q", None, 0))

    def test_malformed_traces_never_count_as_first_differences(self):
        trace = self.trace()
        for old, new in (('"known": 85', '"known": 1'), ('"known": 85', '"known": 256'),
                         ('"event": 4', '"event": 2'), ('"value": 0', '"value": false'),
                         ('"known": 85', '"known": 85, "known": 85'),
                         ('"q": {', '"p": {'), ("interpreter", "orc"), ('"event": 1', '"event": true')):
            with self.subTest(old=old, new=new), self.assertRaises(ValueError):
                compare(self.rows, self.outputs, trace.replace(old, new))
        with self.assertRaises(ValueError):
            compare(self.rows, self.outputs, trace + "\n{}")

    def test_implicit_failure_prefix(self):
        good = '{"sample":1,"before":null,"after":{"q":0}}\n'
        implicit(self.rows[:1], self.outputs, good, prefix=True)
        for rows, trace in ((self.rows[:1], ""), (self.rows[:1], good * 2),
                            (self.rows[:1], good.replace("null", "{}")), (self.rows[:2], good * 2)):
            with self.assertRaises(ValueError):
                implicit(rows, self.outputs, trace, prefix=True)
