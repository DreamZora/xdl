"""Synthetic IR cells cover safe, uncertain, proven bad and intentional cases."""
import unittest

from .analyze import Cone, check


def graph(ops):
    signals = dict(x=dict(type="uint[4]", width=4, role="input"),
                   z=dict(bind=len(ops)-1, role="wire"))
    nodes = [dict(id=i, op=op, width=w, args=args, type=f"uint[{w}]",
                  at=dict(column=4, end_column=6, line=3), **attrs)
             for i, (op, w, args, attrs) in enumerate(ops)]
    return dict(source="probe.xum", signals=signals, nodes=nodes)


class AnalysisTests(unittest.TestCase):
    def setUp(self):
        self.ops = [("ref", 4, [], dict(signal="x")), ("const", 4, [], dict(value=1)),
                    ("+%", 4, [0, 1], {})]
        self.cone = Cone(graph(self.ops), "z", False)

    def test_policy_is_external(self):
        p = [dict(x=15)]
        self.assertEqual(check(self.cone, 4, [{}])["status"], "unknown")
        self.assertEqual(check(self.cone, 4, [dict(x=(0, 14))])["status"], "safe")
        self.assertEqual(check(self.cone, 4, [{}], p)["status"], "counterexample")
        answer = check(self.cone, 4, [{}], p, wrap=True)
        self.assertEqual(answer["status"], "intentional_wrap")
        self.assertEqual(answer["witness"]["encoded"], 0)
        self.assertEqual(answer["site"]["line"], 3)
        with self.assertRaises(ValueError):
            check(self.cone, 3, [dict(x=(0, 14))], p)

    def test_unproven_intermediate_and_unsupported_operation(self):
        for op in ("+%", "*"):
            c = Cone(graph(self.ops + [(op, 4, [2, 0], {})]), "z", False)
            self.assertEqual(check(c, 8, [{}])["status"], "unknown")

    def test_extension_checks_source_bit(self):
        ops = [self.ops[0], ("bit_at", 1, [0], dict(low=3)), ("cat", 5, [1, 0], {})]
        cone = Cone(graph(ops), "z", True)
        self.assertEqual(cone.evaluate(dict(x=(-8, -1))), (-8, -1))
        ops[1][3]["low"] = 2
        bad = check(Cone(graph(ops), "z", True), 5, [{}])
        self.assertEqual(bad["status"], "unknown")
