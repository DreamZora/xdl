"""Small hand-built IR fixtures, independent of the compiler and project examples."""

import json
from pathlib import Path
import subprocess
import sys
from unittest import TestCase

from xumi_tools.ranges import check


def graph(op="+%", *, intermediate=False):
    nodes = []
    signals = {"x": dict(role="input", width=3, type="uint[3]")}

    def add(op, *args, width=3, **kw):
        i = len(nodes)
        nodes.append(dict(id=i, op=op, width=width, args=args, **kw,
                          type=f"uint[{width}]" if width > 1 else "bit",
                          at=dict(line=i + 1, column=1, end_column=3)))
        return i

    x = add("ref", signal="x")
    one = add("const", value=1)
    width = 4 if op == "+&" else 3
    result = add(op, x, one, width=width)
    if intermediate:
        result = add("slice", result, low=1, width=2)
    signals["out"] = dict(role="output", width=nodes[result]["width"], drive=result)
    return dict(format="xumi-ir-v1", source="demo.xum", module="Demo",
                parameters={}, nodes=nodes, signals=signals)


class Ranges(TestCase):
    def test_signed_add_and_subtract(self):
        for op, endpoint, exact, encoded in (("+%", 3, 4, -4), ("-%", -4, -5, 3)):
            report = check(graph(op), "out", signed=True)
            self.assertEqual(report["status"], "counterexample")
            witness = report["witness"]
            self.assertEqual(witness["inputs"], {"x": endpoint})
            self.assertEqual((witness["exact"], witness["actual"]), (exact, encoded))

    def test_unsigned_compare_even_when_signed(self):
        for op, expected in (("<", 2), ("<=", 2), (">", 1), (">=", 1),
                             ("==", 2), ("!=", 1)):
            g = graph()
            g["nodes"][2].update(op=op, width=1, type="bit")
            g["nodes"] += [dict(g["nodes"][1], id=3, value=2),
                           dict(g["nodes"][1], id=4, op="mux", args=[2, 1, 3])]
            g["signals"]["out"]["drive"] = 4
            report = check(g, "out", signed=True, assume={"x": (-4, -1)})
            self.assertEqual(report["bound"], [expected, expected], op)

    def test_original_and_candidate_width(self):
        self.assertEqual(check(graph("+&"), "out")["bound"], [1, 8])
        narrow = check(graph("+&"), "out", bits=3)
        self.assertEqual(narrow["witness"]["actual"], 8)
        self.assertEqual(narrow["witness"]["encoded"], 0)
        wider = check(graph(), "out", bits=4)
        self.assertEqual(wider["witness"]["actual"], 0)
        self.assertEqual(wider["witness"]["encoded"], 8)
        self.assertEqual(check(graph(), "out", intentional_wrap=True)["status"], "intentional_wrap")
        limited = check(graph(), "out", allowed=(0, 3))
        self.assertEqual(limited["witness"]["reason"], "outside allowed interval")
        self.assertEqual(limited["witness"]["exact"], 4)

    def test_half_tie_contract_before_and_after_narrowing(self):
        # (x - 1) at x=3 is exactly round_even(3/2); 1-bit storage wraps to zero.
        result = check(graph("-%"), "out", bits=1, assume={"x": (3, 3)}, round_even=("x", 1))
        info = result["round_even"]
        self.assertEqual((info["mismatches"], info["ties"]), (0, 1))
        self.assertEqual(info["max_abs_error"], [1, 2])
        self.assertEqual(info["max_actual_abs_error"], [1, 2])
        self.assertEqual(info["max_encoded_abs_error"], [3, 2])
        self.assertEqual(result["witness"]["reason"], "overflow")

    def test_unknown_is_not_a_sampled_bound(self):
        for g, options, reason in (
            (graph(intermediate=True), {}, "intermediate wrap"),
            (graph("unsupported"), {}, "unsupported operator"),
            (graph("+&"), dict(signed=True), "unsupported operator"),
            (graph(), dict(limit=7), "enumeration limit"),
        ):
            report = check(g, "out", **options)
            self.assertEqual(report["status"], "unknown")
            self.assertIn(reason, report["reason"])
            self.assertNotIn("bound", report)
        report = check(graph(intermediate=True), "out")
        self.assertEqual(report["at"]["line"], 3)
        self.assertEqual((report["checked"], report["inputs"]), (7, {"x": 7}))

    def test_bad_requests(self):
        for options in (
            dict(assume={"x": (4, 2)}), dict(assume={"x": (-1, 3)}),
            dict(assume={"out": (0, 1)}), dict(unsigned=["typo"]),
            dict(limit=0), dict(bits=0), dict(allowed=(0, 8)),
            dict(round_even=("typo", 2)), dict(round_even=("x", 0)),
            dict(round_even=("x", 1), signed=True, unsigned=["x"]),
            dict(intentional_wrap=True, bits=1), dict(intentional_wrap=True, allowed=(0, 1)),
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                check(graph(), "out", **options)
        for name in ("x", "missing"):
            with self.assertRaises(ValueError):
                check(graph(), name)
        with self.assertRaisesRegex(ValueError, "format|expected"):
            check(graph() | {"format": "old"}, "out")

    def test_cli(self):
        def run(*args, data=None):
            return subprocess.run([sys.executable, "-m", "xumi_tools.ranges", "-", "out", *args],
                                  capture_output=True, text=True, cwd=Path(__file__).resolve().parents[2],
                                  input=json.dumps(graph()) if data is None else data, timeout=5)

        for options, status, code in (
            ([], "counterexample", 1), (["--limit", "3"], "unknown", 3),
            (["--intentional-wrap"], "intentional_wrap", 0), (["--assume", "x=0:6"], "safe", 0),
        ):
            result = run(*options)
            self.assertEqual((result.returncode, result.stderr), (code, ""))
            self.assertEqual(json.loads(result.stdout)["status"], status)
        for result in (run(data="{"), run("--assume", "x=1:1", "--assume", "x=2:2"),
                       run("--assume", "bad"), run("--bits", "-1")):
            self.assertEqual((result.returncode, result.stdout), (2, ""))
            self.assertIn("E_RANGE_INPUT", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
