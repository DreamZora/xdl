"""Check the archived reports without calling a synthesis or simulation tool."""
from hashlib import sha256
import json
import unittest

from . import CASES, EXAMPLE, HERE, LINKS, STAGE58, TOP, contract, digest, vectors
from .__main__ import model_variants, verdict


class Pipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.evidence = json.loads((HERE / "results.json").read_bytes())
        cls.prior = json.loads((STAGE58 / "results.json").read_bytes())["results"][TOP]

    def test_inputs(self):
        self.assertEqual(self.evidence["trace"], sha256(vectors().encode()).hexdigest())
        self.assertEqual(self.evidence["source"], digest(EXAMPLE / "Tagged.xum"))
        self.assertEqual(set(self.evidence["results"]), set(CASES))
        for name in CASES:
            self.assertEqual(self.prior[name]["trace"], self.evidence["trace"])
            self.assertEqual(self.prior[name]["source"], self.evidence["source"])
            self.assertEqual(set(self.evidence["results"][name]), {"flat", "leaf"})
            for view, row in self.evidence["results"][name].items():
                model = self.prior[name]["package"]["LabTagged.v"]
                plan = json.dumps(contract(name, view, model), sort_keys=True, indent=2) + "\n"
                self.assertEqual(row["contract"], sha256(plan.encode()).hexdigest())
                self.assertRegex(row["netlist"], r"^[0-9a-f]{64}$")

    def test_observations(self):
        for name, views in self.evidence["results"].items():
            prior = self.prior[name]
            for view, row in views.items():
                actual = verdict(name, view)
                self.assertEqual(row["mismatches"], prior["mismatches"])
                self.assertEqual(row["events"], prior["events"])
                self.assertEqual(row["binding"], "checked")
                self.assertEqual(row["timing"], "not_run")
                self.assertEqual([row["first"]["event"]] if row["first"] else [], prior["first"])
                self.assertEqual({k: row[k] for k in actual}, actual)

    def test_sampled_inputs(self):
        rows = [json.loads(line)["inputs"] for line in vectors().splitlines()]
        self.assertEqual(rows[0]["clk"], 0)
        edges = [b for a, b in zip(rows, rows[1:]) if a["clk"] < b["clk"]]
        self.assertEqual(len(edges), 1025)
        self.assertTrue(any(v["rst"] and not v["ce"] for v in edges))
        for a, b in zip(rows, rows[1:]):
            if b["clk"] > a["clk"]:
                self.assertEqual(b, dict(a, clk=1))

    def test_effect_of_pins(self):
        views = self.evidence["results"]["rerouted"]
        self.assertEqual(views["flat"]["status"], "passed")
        self.assertEqual(views["flat"]["pins"]["status"], "not_run")
        self.assertEqual(views["leaf"]["functional_replay"], "passed")
        self.assertEqual(views["leaf"]["status"], "failed")
        self.assertEqual(views["leaf"]["pins"], dict(status="failed", checked=7, mismatches=LINKS[3:]))

    def test_rejections(self):
        self.assertEqual(set(self.evidence["rejected"]),
                         {"truncated", "omitted_output", "changed_model", "lost_register",
                          "stale_receipt", "sampling_race", "initial_high", "no_clock",
                          "extra_output", "floating_internal"})
        source = (EXAMPLE / "local/LabTagged.v").read_text()
        for name, variant, reason in model_variants(source):
            self.assertNotEqual(source, variant)
            self.assertEqual(self.evidence["bad_models"][name], sha256(variant.encode()).hexdigest())
            self.assertEqual(self.evidence["rejected"][name], reason)
