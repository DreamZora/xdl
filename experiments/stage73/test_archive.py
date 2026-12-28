"""Offline checks for identities, independent stimuli, fault coverage and cost."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import HERE, TOP, packet
from .audit import expected, scope, sealed
from .grade import WIDTHS


class Check(unittest.TestCase):
    def setUp(self):
        self.report = json.loads((HERE/"results.json").read_text())

    def test_first_grades_match_paired_replay(self):
        self.assertEqual(set(self.report["cases"]), set(TOP))
        total = 0
        for case in TOP:
            _, grade = sealed(case)
            self.assertEqual(self.report["programs"]["baseline"], grade["compiler"])
            self.assertTrue(grade["result"]["passed"])
            replay = deepcopy(self.report["cases"][case]["first"])
            self.assertEqual(set(replay), {str(mode) for mode in WIDTHS[case]})
            for mode in WIDTHS[case]:
                row = replay[str(mode)]
                self.assertIsNone(row.pop("failure"))
                self.assertEqual((row["mismatches"], row["wrong"]), (0, []))
                signals = "".join(json.dumps(dict(inputs=json.loads(s)["inputs"]), sort_keys=True)+"\n"
                                  for s in expected(case, mode))
                self.assertEqual(row["stimulus"], sha256(signals.encode()).hexdigest())
                self.assertEqual(row["samples"], signals.count("\n"))
                total += row["samples"]
            self.assertEqual(replay, grade["result"]["configurations"])
            self.assertEqual(set(self.report["replay_ns"][case]), {"candidate", "baseline"})
        self.assertEqual(total, 12630)

    def test_failing_changes(self):
        for case, count in zip("ABC", [4572, 111, 308], strict=True):
            group = self.report["cases"][case]
            for label in ("original", "fault"):
                self.assertEqual(group[label].keys(), group["first"].keys())
                for mode, row in group[label].items():
                    self.assertIn(f"E_MISMATCH: sample {row['first']} phase=after", row["failure"])
                    self.assertGreater(row["mismatches"], 0)
                    self.assertEqual(row["stimulus"], group["first"][mode]["stimulus"])
            self.assertEqual(sum(r["mismatches"] for r in group["fault"].values()), count)
        constraints = self.report["cases"]["D"]
        self.assertIsNone(constraints["fault"]["day"]["failure"])
        fault = constraints["fault"]["night"]
        self.assertEqual(fault["failure"]["wrong"], ["trip_clear"])
        self.assertEqual(fault["failure"]["source"]["file"], "night.xdlt")
        self.assertEqual(fault["trace"], constraints["first"]["night"]["trace"])
        self.assertEqual(fault["timing"]["trip_clear"], ["215", "620"])

    def test_same_cost_can_hide_a_mistake(self):
        group = self.report["cases"]["B"]
        for mode in group["first"]:
            self.assertEqual({g[mode]["registers"] for g in group.values()}, {int(mode)+2})
            self.assertEqual(len({g[mode]["cells"] for g in group.values()}), 1)
        self.assertEqual(self.report["cases"]["C"]["first"]["13"]["cells"], 143)

    def test_scope_detects_unrelated_changes(self):
        with TemporaryDirectory() as root:
            for case in TOP:
                packet(case, Path(root))
                directory = Path(root)/case
                path = directory/(TOP[case]+".xdl")
                path.write_text("// unrelated\n"+path.read_text())
                self.assertEqual(scope(case, directory), [path.name])

    def test_binding_coordinates(self):
        older, newer = (self.report["editor"][version] for version in ("baseline", "candidate"))
        self.assertEqual(older["overlay"], newer["overlay"])
        self.assertEqual(older["trace"]["bound_rtl"], newer["trace"]["bound_rtl"])
        for lang in ("v", "sv"):
            self.assertIsNone(older["trace"]["coordinates"][lang]["bound"])
            self.assertEqual(newer["trace"]["coordinates"][lang],
                             dict(logical=26, bound=18, physical=8))

    def test_release_candidate_reconstructs_exact_report(self):
        # The only fields that changed in the final run were binary identity
        # and replay elapsed time. Reconstruct the original canonical bytes.
        delta = json.loads((HERE/"rc1.json").read_text())
        self.assertEqual(sha256((HERE/"results.json").read_bytes()).hexdigest(),
                         delta["original_sha256"])
        programs = {key: row["compiler"] for key, row in delta["packages"].items()}
        self.assertEqual(programs["baseline"], self.report["programs"]["baseline"])
        self.assertEqual(delta["packages"]["candidate"]["version"], "1.0.0-rc.1")
        self.assertEqual(set(delta["replay_ns"]), set(TOP))
        for times in delta["replay_ns"].values():
            self.assertEqual(set(times), {"baseline", "candidate"})
            self.assertTrue(all(t > 0 for t in times.values()))
        report = dict(self.report, programs=programs, replay_ns=delta["replay_ns"])
        raw = (json.dumps(report, sort_keys=True, indent=2)+"\n").encode()
        self.assertEqual(sha256(raw).hexdigest(), delta["report_sha256"])
