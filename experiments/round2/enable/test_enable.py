"""Offline checks with no compiler, ORC or EDA dependencies."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ...stage5.runner import edit
from .cases import CASES, FIRST, ROOT, VECTORS, inputs
from .check import LIB, logic, prepare, snippet


class WordEnableTests(unittest.TestCase):
    def test_oracles(self):
        self.assertEqual({t: len(inputs(t)[1]) for t in CASES},
                         {"Fir5": 795, "FixedPipe": 1767, "Counter": 99})
        _, rows = inputs("Counter")
        self.assertEqual([p["enable"] for p, _, _ in rows[:3]], [0, 0, 1])
        self.assertTrue(all(prev[1] == now[2] for prev, now in zip(rows, rows[1:])))
        _, fixed = inputs("FixedPipe")
        pins, after, before = fixed[FIRST["FixedPipe"]["blocked_update"][0]-1]
        self.assertTrue(before["valid_out"])
        self.assertFalse(pins["ready_out"])
        self.assertEqual(after["y"], before["y"])
        self.assertEqual(after["seq_out"], before["seq_out"])

    def test_only_one_word_changes(self):
        for top, base in CASES.items():
            with self.subTest(top=top), TemporaryDirectory() as directory:
                original = (ROOT / base.SOURCES[0]).read_text()
                explicit, case = prepare(Path(directory), top, False)
                self.assertEqual(explicit.SOURCES[0].read_text(), original)
                trial, replay = prepare(Path(directory), top, True)
                self.assertEqual(case.vectors, replay.vectors)
                self.assertEqual(trial.SOURCES[-1], LIB)
                call, update = snippet(top, True).splitlines(keepends=True)
                text = trial.SOURCES[0].read_text()
                recovered = edit(edit(text, call, ""), update, snippet(top, False))
                self.assertEqual(recovered, original)
                self.assertEqual(len(trial.GRAPH[top]), len(base.GRAPH[top]) + 1)

    def test_mutations_are_unique_and_reversible(self):
        for top in CASES:
            for component in (False, True):
                with self.subTest(top=top, component=component), TemporaryDirectory() as tmp:
                    spec, _ = prepare(Path(tmp), top, component)
                    self.assertEqual(spec.FAULTS.keys(), FIRST[top].keys())
                    for name, (file, src, bad, diff) in spec.FAULTS.items():
                        text = (Path(tmp) / file).read_text()
                        mutated = edit(text, src, bad)
                        self.assertNotEqual(mutated, text)
                        self.assertEqual(mutated.replace(bad, src, 1), text)
                        self.assertEqual(diff, FIRST[top][name])

    def test_depth_stops_at_state(self):
        cells = [
            dict(type="$_NOT_", connections=dict(A=[5], Y=[2])),
            dict(type="$_AND_", connections=dict(A=[2], B=[3], Y=[4])),
            dict(type="$_DFF_P_", connections=dict(D=[4], Q=[5])),
            dict(type="$scopeinfo")
        ]
        counts = logic(cells)
        self.assertEqual(counts["combinational"], 2)
        self.assertEqual(counts["depth"], 2)
        self.assertEqual(counts["metadata"], 1)
        with self.assertRaisesRegex(ValueError, "multiple drivers"):
            logic(cells + [cells[0]])

    def test_archives_share_sources_and_outputs(self):
        costs = json.loads(LIB.with_name("cost.json").read_text())
        report = json.loads(LIB.with_name("results.json").read_text())
        self.assertEqual(set(report["engines"]), {"interpreter", "orc"})
        self.assertFalse(report["quick"])
        for top in CASES:
            for form in ("explicit", "component"):
                result, cost = report["cases"][top][form], costs[top][form]
                self.assertEqual(cost["compiler"], report["engines"]["interpreter"]["sha256"])
                self.assertEqual(result["mapping"]["sources"], cost["sources"])
                self.assertEqual(result["vectors_sha256"], VECTORS[top])
                self.assertEqual(cost["vectors_sha256"], VECTORS[top])
                self.assertEqual(result["mapping"]["state_bits"], cost["counts"]["register_bits"])
                for step in ("check", "replay", "fault", "repair"):
                    for mode in ("warm", "cold"):
                        self.assertEqual(len(cost["times_ns"][step][mode]), 101)
                for target in ("v", "sv", "rtlil", "gates"):
                    self.assertEqual(len(cost["cold"][target]["ns"]), 7)
                    self.assertEqual(cost["cold"][target]["sha256"],
                                     result["hardware"][target]["sha256"])
