"""Offline cross-checks of the two-cycle mapping comparison."""
from copy import deepcopy
from decimal import Decimal
from hashlib import sha256
from itertools import product
import unittest

from xumi_tools.project import digest
from xumi_tools.timing import LIBRARIES
from ..stage30c import FORMATS, vectors
from ..stage30c.measure import load
from ..stage35a import DRIVE, PROFILES, script
from ..stage35b.support import pairs
from . import WIDTH, RADIX, DELAY, HERE, source
from .__main__ import BASE, decide
from .paths import SLOW, MODES, delta


class Results(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load(HERE/"report.json")
        cls.rows = cls.data["rows"]
        cls.cases = {(r["fmt"], r["profile"]): r for r in cls.rows}
        cls.base = {r["fmt"]: r for r in load(BASE)["rows"] if r["width"] == WIDTH and r["radix"] == RADIX}

    def test_same_circuit_and_constraints(self):
        self.assertEqual(self.data["baseline"], digest(BASE))
        self.assertEqual(self.data["libraries"], LIBRARIES)
        self.assertEqual([(r["fmt"], r["profile"]) for r in self.rows], list(product(FORMATS, PROFILES)))
        for (fmt, profile), row in self.cases.items():
            self.assertEqual((row["width"], row["radix"], row["latency"]), (65, "8x9", 2))
            hashes = row["sha256"]
            self.assertEqual(hashes["Probe.xum"], sha256(source().encode()).hexdigest())
            self.assertEqual(hashes["map.ys"], sha256(script(profile).encode()).hexdigest())
            self.assertEqual(hashes.get("abc.constr"), sha256(DRIVE.encode()).hexdigest() if profile != "base" else None)
            for name, old in self.base[fmt]["sha256"].items():
                if profile == "base" or name not in ("map.ys", "mapped.v"):
                    self.assertEqual(hashes[name], old)
            if profile == "base":
                for key in ("mapped", "views", "generic", "cut"):
                    self.assertEqual(row[key], self.base[fmt][key])

    def test_behavior_and_faults(self):
        for row in self.rows:
            self.assertEqual(row["proof_frame"], DELAY+2)
            self.assertEqual(row["vectors"], len(list(vectors(WIDTH))))
            self.assertEqual((row["mapped_proof"], row["dropped_msb"]), ("proved", "witness"))
            expected = dict(selected=0, valid=0, multiple=0)
            self.assertEqual(row["first_fault"], dict(event=6, vector=1, expected=expected,
                                                      actual=dict(expected, multiple=1)))
            self.assertEqual(row["cut"]["missing"], 2)
            self.assertTrue(row["cut"]["diagnostic"].startswith("E_COVERAGE:"))

    def test_states_and_paths(self):
        edges = set(pairs(WIDTH, RADIX, True))
        regs = {a for a, _ in edges} & {b for _, b in edges}
        self.assertEqual((len(edges), len(regs)), (1067, 205))
        for row in self.rows:
            self.assertEqual(row["pairs"], len(edges))
            for kind in ("generic", "mapped"):
                self.assertEqual(row[kind]["flops"], len(regs))
            self.assertEqual(set(row["views"]), set(LIBRARIES))
            for view in row["views"].values():
                self.assertEqual(view["observed"], 2*len(edges))
                for m in MODES:
                    path = view[m]
                    self.assertIn((path["start"], path["end"]), edges)
                    slack = (path["required_fs"]-path["arrival_fs"]) * (1 if m == "max" else -1)
                    self.assertLessEqual(abs(slack - Decimal(path["slack_ns"])*10**6), 2)
                    self.assertEqual(slack < 0, path["violations"] > 0)
            point = row["views"][SLOW]["max"]
            worst = row["slow_setup"]["worst"]
            for k in ("start", "end", "slack_ns"):
                self.assertEqual(worst[k], point[k])
            arrival = sum(Decimal(hop["delay_ns"]) for hop in worst["hops"])
            self.assertLessEqual(abs(arrival*10**6-point["arrival_fs"]), len(worst["hops"])/2)
            old = self.base[row["fmt"]]["views"][SLOW]["max"]
            for k in ("start", "end"):
                self.assertEqual(row["slow_setup"]["base_pair"][k], old[k])

    def test_regression_counts(self):
        for fmt, profile in product(FORMATS, ("size", "tight")):
            new = self.cases[fmt, profile]
            views = self.data["paths"][fmt+"-"+profile]
            for corner, mode in product(LIBRARIES, MODES):
                diff = views[corner][mode]
                self.assertEqual(diff["io_unchanged"], 132)
                violations = self.base[fmt]["views"][corner][mode]["violations"]
                for stage, count in (("first", 556), ("second", 379)):
                    group = diff[stage]
                    self.assertEqual(sum(group[k] for k in ("improved", "regressed", "unchanged")), count)
                    self.assertEqual(group["largest_loss"] is None, group["regressed"] == 0)
                    self.assertEqual(group["introduced"], [])
                    for point in group["fixed"]:
                        self.assertLess(Decimal(point["base_ns"]), 0)
                        self.assertGreaterEqual(Decimal(point["candidate_ns"]), 0)
                    violations -= len(group["fixed"])
                self.assertEqual(violations, new["views"][corner][mode]["violations"])
        fixed = self.data["paths"]["gates-size"][SLOW]["max"]["second"]["fixed"]
        self.assertEqual({(p["start"], p["end"]) for p in fixed},
                         {(f"p1_{i}[0]", "many_r[0]") for i in (0, 8, 16)})

    def test_decision_and_control(self):
        self.assertEqual(decide(self.rows), self.data["selected"])
        self.assertEqual(self.data["selected"], "size")
        bad = {(r["fmt"], r["profile"], c, m): v[m]["violations"]
               for r in self.rows for c, v in r["views"].items() for m in MODES if v[m]["violations"]}
        self.assertEqual(bad, {("gates", p, SLOW, "max"): 3 for p in ("base", "tight")})
        broken = deepcopy(self.rows)
        row, = [r for r in broken if r["profile"] == "size" and r["fmt"] == "gates"]
        row["views"][SLOW]["min"]["violations"] = 1
        self.assertIsNone(decide(broken))
        with self.assertRaisesRegex(ValueError, "E_CASE"):
            decide(broken[:-1])
        a, b = ("req[0]", "entry[0]", "min"), ("p1_8[0]", "many_r[0]", "min")
        old = dict.fromkeys((a, b, ("entry[0]", "p1_0[0]", "min")), (1, 1, Decimal(0)))
        new = {**old, b: (0, 1, Decimal("-0.000001"))}
        self.assertEqual(len(delta(old, new, "min")["second"]["introduced"]), 1)
        new[a] = new[b]
        with self.assertRaisesRegex(ValueError, "E_IO"):
            delta(old, new, "min")

    def test_shared_load_on_largest_losses(self):
        for fmt in FORMATS:
            point = self.data["loads"][fmt]
            groups = self.data["paths"][fmt+"-size"][SLOW]["max"]
            losses = [groups[stage]["largest_loss"] for stage in ("first", "second") if groups[stage]["regressed"]]
            worst = min(losses, key=lambda p: Decimal(p["delta_ns"]))
            for k in ("start", "end", "delta_ns"):
                self.assertEqual(point[k], worst[k])
            self.assertEqual(point["base"]["fanout"], point["size"]["fanout"])
            for profile, key in (("base", "base_ns"), ("size", "candidate_ns")):
                path = point[profile]
                self.assertEqual(path["slack_ns"], worst[key])
                self.assertLessEqual(abs(path["required_fs"] - path["arrival_fs"] -
                                         Decimal(path["slack_ns"])*10**6), 2)
                sink, = path["changed"]
                trace = self.cases[fmt, profile]["slow_setup"]["base_pair"]["hops"]
                self.assertEqual(sink["on_base_pair"], fmt == "gates")
                self.assertEqual(sink["on_base_pair"], any(
                    hop["pin"].partition("/")[0] == sink["instance"] and hop["cell"] == sink["cell"]
                    for hop in trace))
            self.assertLess(Decimal(point["base"]["changed"][0]["capacitance_ff"]),
                            Decimal(point["size"]["changed"][0]["capacitance_ff"]))
