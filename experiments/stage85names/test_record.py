"""Replay the independently chosen names, snapshots and expected observations offline."""
import json
import unittest

from ..evidence import read_json
from ..round2.names import REDUCED
from ..round2.names.runner import CASES, TARGETS
from ..round_robin.oracle import score, vectors
from ..stage82patch.oracle import replay
from . import HERE, locate, preview, sites
from .__main__ import HOLDOUT, holdout


class Record(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((HERE/"results.json").read_text())

    def test_program_and_roles(self):
        stamp = read_json(HOLDOUT, "experiments/stage83build/rc2/results.json")
        self.assertEqual(stamp["builds"][0]["package"], self.data["package"])
        self.assertEqual(set(self.data["declarations"]), CASES.keys())
        for key, (_, word, line, column, count) in CASES.items():
            record = self.data["declarations"][key]
            self.assertEqual(record["sites"], count)
            self.assertIn(f"Try '{word}_data'", record["first"]["message"])
            at = record["first"]["primary"]
            self.assertEqual((at["line"], at["column"], at["end_column"]), (line, column, column+len(word)))
        self.assertEqual(set(self.data["pins"]), REDUCED)
        for probe in self.data["pins"].values():
            self.assertEqual(set(probe["restricted"]), {"declaration", "selection"})
            self.assertEqual(set(probe["reduced"]), set(TARGETS))
        self.assertEqual(set(self.data["channels"]), {"event", "async_fifo"})
        for row in self.data["channels"].values():
            self.assertEqual(row["references"], [dict(line=12, column=19, end_column=28)])
            self.assertEqual(row["ambiguous"]["code"], "E_NAME")

    def test_real_author_errors_and_controls(self):
        data = self.data["patch"]
        self.assertFalse(data["first"]["checked"])
        self.assertNotIn("review", data["first"])
        for k, code, pos in (("first", "E_NAME", (16, 49)), ("next", "E_RESET", (12, 22))):
            diag = data["first"][k]
            self.assertEqual(diag["code"], code)
            self.assertEqual((diag["primary"]["line"], diag["primary"]["column"]), pos)
        cases = [entry["hardware"] for entry in self.data["declarations"].values()]
        for phase, total in (("initial", 290), ("modified", 373)):
            record = data[phase]
            self.assertEqual(len(sites(record["result"]["review"])), 3)
            case = record["hardware"]
            self.assertEqual(case["trace"]["events"], len(replay(phase == "modified")[0])*3)
            self.assertEqual(sum(case["cells"]["rd_fire"].values()), total)
            cases.append(case)
        cases.append(self.data["holdout"])
        self.assertEqual(sum(len(c["outputs"]) for c in cases), 15)
        for case in cases:
            self.assertTrue(all(set(values) == set(TARGETS) for values in case["outputs"].values()))
            for target in TARGETS:
                self.assertEqual(len({v[target] for v in case["outputs"].values()}), len(case["outputs"]))
            if case["cells"]:
                self.assertEqual(case["cells"].keys(), case["outputs"].keys())
                self.assertTrue(all(c == next(iter(case["cells"].values())) for c in case["cells"].values()))

    def test_independent_responses(self):
        spec, broken, answers, variants, locations = holdout()
        given = answers["aided"]["received"]
        self.assertEqual(answers["original"]["received"], {"first": given["first"]})
        error = given["first"]
        at = error["primary"]
        self.assertEqual(at["file"], "RoundRobinTx.xdl")
        self.assertEqual(spec["error"], f'{spec["top"]}:{at["line"]}:{at["column"]}: '
                         f'{error["code"]}: {error["message"]} (end column {at["end_column"]})')
        plan = locate("RoundRobinTx.xdl", broken, error)
        self.assertEqual(given["review"], plan)
        self.assertEqual({(s["file"], s["line"], s["column"]) for s in sites(plan)}, locations)
        for name, files in variants.items():
            self.assertEqual(preview(broken, dict(plan, proposed=name)), files)
        checked = self.data["holdout"]
        self.assertEqual(set(checked["outputs"]), set(variants))
        self.assertEqual(sum(checked["cells"][spec["original"]].values()), 231)
        rows = list(vectors())
        self.assertEqual(checked["trace"]["samples"], len(rows))
        self.assertEqual(checked["trace"]["score"], score(rows))
