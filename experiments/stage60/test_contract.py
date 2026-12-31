"""Probe the independent trace and exact endpoint requirements without a simulator."""
from io import StringIO
import json
from unittest import TestCase

from xumi_tools.replay import contract, inspect, pack, prepare
from xumi_tools.replay.runner import compare


def plan(**kwargs):
    return contract(json.dumps(dict(dict(format="xumi-replay-v1", top="T", cells={"Reg": 1},
                                         inputs={"clk": 1, "d": 2}, outputs={"q": 2, "r": 1},
                                         links=[], clocks={"clk": "falling"}, events=3, warmup=1), **kwargs)))


class Contract(TestCase):
    def test_reserved_and_wrong_values(self):
        for fields in (dict(format="other"), dict(top="T; extra"), dict(foo=1),
                       dict(clocks={"d": "rising"}), dict(clocks={"clk": "high"}),
                       dict(outputs={"clk": 1}), dict(outputs={}), dict(inputs={"d": 0}),
                       dict(cells={"Reg": True}), dict(cells={}), dict(events=True),
                       dict(warmup=True), dict(warmup=3), dict(events=0),
                       dict(model=dict(files={}, defines=[], sources=["m.v"]))):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                plan(**fields)
        with self.assertRaisesRegex(ValueError, "duplicate key"):
            contract('{"top":"T","top":"U"}')

    def test_exact_unknowns_and_no_truncation(self):
        ports = {"a": 1, "b": 4}
        self.assertEqual(pack(dict(a=None, b="xz10"), ports, True), "xxz10")
        for invalid in ("1", "0x?0", "1234", True, 16, -2, 1.0):
            with self.assertRaises(ValueError):
                pack(dict(a=1, b=invalid), ports, True)
        for invalid in (None, "0010", "xxxx"):
            with self.assertRaises(ValueError):
                pack(dict(a=0, b=invalid), ports)
        with self.assertRaises(ValueError):
            pack(dict(a=1, b=0, extra=0), ports)

    def test_falling_clock_and_complete_trace(self):
        rows = [dict(inputs=dict(clk=1, d=2)),
                dict(inputs=dict(clk=0, d=2), expect=dict(q=2, r=None)),
                dict(inputs=dict(clk=1, d=3), expect=dict(q=2, r=0))]
        inputs, oracle = StringIO(), StringIO()
        self.assertEqual(prepare(plan(), map(json.dumps, rows), inputs, oracle),
                         {"clk": {"edge": "falling", "checked": 1}})
        self.assertEqual(inputs.getvalue(), "110\n010\n111\n")
        self.assertEqual(oracle.getvalue(), "10x\n100\n")
        lines = "1 xxx\n2 10z\n3 010\n"
        result = compare(plan(), StringIO(lines), StringIO(oracle.getvalue()))
        self.assertEqual(result["mismatches"], 2)
        self.assertEqual(result["first"], dict(event=2, port="r", expected="x", actual="z"))
        for altered in (lines[:-6], lines + "4 010\n", lines.replace("3 010", "2 010"), "1 xx\n"):
            with self.assertRaises(ValueError):
                compare(plan(), StringIO(altered), StringIO(oracle.getvalue()))
        for invalid in [rows[:-1], rows + [rows[-1]], [dict(rows[0], expect={}), *rows[1:]],
                        [rows[0], dict(rows[1], inputs={"clk": 0, "d": 1}), rows[2]]]:
            with self.assertRaises(ValueError):
                prepare(plan(), map(json.dumps, invalid), StringIO(), StringIO())

    def test_indexed_pins_cannot_double_count_a_bus(self):
        ports = dict(clk=dict(direction="input", bits=[2]), d=dict(direction="input", bits=[3, 4]),
                     q=dict(direction="output", bits=[5, 6]), r=dict(direction="output", bits=[7]))
        cell = dict(type="Reg", connections=dict(D=[3, 4], Q=[5, 6], R=[7]))
        raw = json.dumps(dict(modules={"T": dict(ports=ports, cells={"stage.0": cell})}))
        links = [["d", "stage.0.D"], ["q[0]", "stage.0.Q[0]"]]
        self.assertEqual(inspect(plan(links=links), raw)["status"], "passed")
        wrong = ["q[1]", "stage.0.Q[0]"]
        self.assertEqual(inspect(plan(links=[wrong]), raw)["mismatches"], [wrong])
        for pair in (["stage.0.D[0]", "d[0]"], ["d[2]", "r"], ["q", "r"], ["q", "q"],
                     ["x", "d"], ["d", "stage.1.D"], ["x"], ["r", "stage.0.R[01]"]):
            with self.subTest(pair=pair), self.assertRaises(ValueError):
                inspect(plan(links=links + [pair]), raw)
