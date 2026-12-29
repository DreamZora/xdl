"""Check independent timing landmarks, transition coverage and the recorded run."""

from hashlib import sha256
from itertools import product
import json
import unittest

from experiments.legacy_release import source as v1_source
from ..stage6a.oracle import vectors_text
from ..stage7d.measure import digest
from ..syntax.verify_rtl import ROOT
from .__main__ import FAULTS, HERE, files, variants
from .cases import DEFAULTS, bounded, modulo, plans, project, sticky


class Transitions(unittest.TestCase):
    def test_modulo_stalls_and_clear(self):
        for n in (1, 3, 8, 17):
            observed = set()
            for inputs, after, before in modulo(n).vectors:
                if not inputs["rst"]:
                    advance = inputs["enable"] and not inputs["clear"]
                    observed.add((before["index"], inputs["enable"], inputs["clear"]))
                    self.assertEqual(before["wrap"], int(advance and after["index"] == 0))
            self.assertEqual(observed, set(product(range(n), range(2), range(2))))

    def test_opposite_requests_at_both_endpoints(self):
        for limit in (1, 5, 16):
            observed = set()
            for inputs, after, before in bounded(limit).vectors:
                if not inputs["rst"]:
                    observed.add((before["value"], inputs["clear"], inputs["up"], inputs["down"]))
                    if inputs["up"] and inputs["down"]:
                        self.assertEqual(after["value"], 0 if inputs["clear"] else before["value"])
            self.assertEqual(observed, set(product(range(limit+1), range(2), range(2), range(2))))

    def test_sticky_collisions(self):
        seen = set()
        for inputs, after, before in sticky(3).vectors:
            if not inputs["rst"]:
                old, events, ack = before["pending"], inputs["set_bits"], inputs["clear_bits"]
                seen.add((old, events, ack))
                self.assertEqual(after["pending"], events | (old & ~ack))
        self.assertEqual(len(seen), 8**3)

    def test_meter_waits_one_edge(self):
        rows = project("SampleMeter", *DEFAULTS["SampleMeter"]).vectors
        self.assertEqual(rows[3][2]["tick"], 0)
        self.assertEqual((rows[4][2]["tick"], rows[4][1]["rise"], rows[4][1]["flags"]), (1, 1, 0))
        # The next edge consumes the pulse. Set wins over acknowledgement.
        self.assertEqual((rows[5][1]["flags"], rows[5][1]["lamp"], rows[5][1]["backlog"]), (1, 0, 0))
        self.assertEqual((rows[11][1]["rise"], rows[12][1]["backlog"], rows[12][1]["lamp"]), (1, 1, 1))

    def test_commit_is_same_edge(self):
        rows = project("BurstMonitor", *DEFAULTS["BurstMonitor"]).vectors
        self.assertEqual((rows[4][2]["addr"], rows[4][2]["commit"]), (3, 0))
        before, after = rows[5][2], rows[5][1]
        self.assertEqual((before["addr"], before["commit"], after["addr"], after["groups"]), (3, 1, 0, 1))
        self.assertEqual((rows[7][1]["stall_start"], rows[8][1]["flags"], rows[11][1]["stall_end"]), (1, 2, 1))

    def test_reset_does_not_gate_wrap(self):
        for name, tick in (("BurstMonitor", "commit"), ("SampleMeter", "tick")):
            case = project(name, *DEFAULTS[name])
            hits = [out for inputs, out, old in case.vectors if inputs["rst"] and old[tick]]
            self.assertTrue(hits)
            for after in hits:
                self.assertEqual(after, {pin: int(pin == "empty") for pin in after})


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((ROOT / HERE / "results.json").read_text())

    def test_inputs_and_refusals(self):
        self.assertEqual(self.report["sources"], {str(p): digest(v1_source(p)) for p in files()})
        self.assertNotEqual(self.report["compiler"], self.report["orc"])
        errors = self.report["refusals"]
        for name in ("XModulo", "XBoundedCounter", "XPulseStretch", "XStickyBits"):
            self.assertIn("E_PARAM", errors[name])
        for name in DEFAULTS:
            self.assertIn("E_IMPORT", errors[name])
            self.assertIn("E_VISIBILITY", errors[name + "_visibility"])
            self.assertIn("E_STALE_MAP", errors[name + "_stale"])

    def test_matrix(self):
        recorded = self.report["cases"]
        self.assertEqual(set(recorded), {case.key for case in plans()})
        totals = {"unit": 0, "explicit": 0, "library": 0}
        for case in plans():
            row = recorded[case.key]
            self.assertEqual(row["vectors"], sha256(vectors_text(case).encode()).hexdigest())
            self.assertEqual((row["samples"], row["state_bits"]), (len(case.vectors), case.state_bits))
            for name in variants(case):
                data = row[name]
                expected = "detected" if name == "fault" else "passed"
                self.assertEqual((data["interpreter"], data["orc"]), (expected, expected))
                self.assertEqual(set(data["hardware"]), {"sv", "v", "rtlil", "gates"})
                if name == "fault":
                    self.assertEqual(data["first_difference"], list(FAULTS[case.key][-1]))
                    self.assertEqual(set(data["hardware"].values()), {"detected"})
                else:
                    totals[name] += row["samples"]
                    for cost in data["hardware"].values():
                        self.assertEqual(cost["flops"], case.state_bits - int(case.params.get("N") == 1))
                        self.assertGreaterEqual(cost["combinational"], cost["depth"])
            if case.name in DEFAULTS:
                self.assertEqual(row["explicit"]["hardware"], row["library"]["hardware"])
        self.assertEqual(totals, dict(unit=5796, explicit=2546, library=2546))

    def test_warm_sessions(self):
        for name, params in DEFAULTS.items():
            rows = self.report["cases"][project(name, *params).key]["session"]
            self.assertEqual([step.get("reused") for step in rows], [0, 6, 4, None, 6, 4])
            self.assertEqual([step.get("plan_reused") for step in rows],
                             [False, True, False, None, True, False])
            self.assertEqual(rows[3]["error"], "E_NAME")
            for index in (2, 5):
                self.assertEqual(set(rows[index]["rebuilt"]), {name, "std$control$$XEdges"})
