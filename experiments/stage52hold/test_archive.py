"""Recompute observations from the sealed pin-only models. No Xumi tools required."""
import json
import re
from unittest import TestCase

from ..stage39c.hardware import expected
from . import CASES, HERE, STYLES, case_name, design, digest, rows, vectors
from .checks import mutations, sources
from .oracle import FAULTS


def simulation_trace(samples, engine):
    trace = [dict(before=row.get("before"), after=row["expect"], sample=i)
             for i, row in enumerate(samples, 1)]
    trace.append(dict(status="ok", engine=engine, checked=len(samples), samples=len(samples)))
    return digest("".join(json.dumps(r, separators=(",", ":"), sort_keys=True)+"\n" for r in trace).encode())


class Archive(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.first = json.loads((HERE/"first.json").read_bytes())
        cls.full = json.loads((HERE/"results.json").read_bytes())
        cls.cases = [(top, p, case_name(top, p)) for top in CASES for p in CASES[top]]

    def test_frozen_materials(self):
        manifest = (HERE/"SHA256SUMS").read_bytes()
        self.assertEqual(digest(manifest), "17f7e96685077ab3b653c48503970583f2ff44ac13ea1b0bf125b0fa449e1d3b")
        for line in manifest.decode().splitlines():
            sha, path = line.split()
            self.assertEqual(sha, digest((HERE/path).read_bytes()))
        self.assertEqual(self.first["files"], {s: sources(s) for s in STYLES})
        self.assertEqual(self.first["compilers"], self.full["compilers"])
        self.assertEqual({k: v[:8] for k, v in self.first["compilers"].items()},
                         dict(interpreter="59d1a94a", orc="8f49cc1e"))
        self.assertEqual(set(self.full["tools"]), {"iverilog", "vvp", "yosys"})
        for archive in (self.first, self.full):
            self.assertEqual(set(archive["results"]), set(STYLES))
            for style in STYLES:
                self.assertEqual(set(archive["results"][style]), {name for _, _, name in self.cases})

    def test_first_and_repeated_observations(self):
        self.assertEqual(len(self.cases), 9)
        totals = dict.fromkeys(CASES, 0)
        for top, p, name in self.cases:
            samples = rows(top, p)
            totals[top] += len(samples)
            self.assertTrue(samples[0]["inputs"]["rst"])
            self.assertNotIn("before", samples[0])
            pins = expected(design(top, p), samples)
            self.assertEqual(len(pins), 2*len(samples)-1)
            pin_hash = digest(("\n".join(pins)+"\n").encode())
            stim = digest(vectors(top, p))
            reports = {e: dict(exit=0, diagnostic="", samples=len(samples), vectors=stim,
                               trace=simulation_trace(samples, e)) for e in self.full["compilers"]}
            for s in STYLES:
                with self.subTest(case=name, style=s):
                    self.assertEqual(self.first["results"][s][name], reports)
                    result = self.full["results"][s][name]
                    self.assertEqual(result["engines"], reports)
                    self.assertEqual({h["trace"] for h in result["hardware"].values()}, {pin_hash})
        self.assertEqual(totals, dict(Peak=2626, Interlock=4334))

    def test_injected_first_differences(self):
        for top, p, name in self.cases:
            samples = rows(top, p)
            for s in STYLES:
                info = self.full["results"][s][name]["faults"]
                self.assertEqual(info.keys(), FAULTS[top].keys())
                self.assertEqual(len(info), 4)
                text = (HERE/s/(top+".xum")).read_text()
                for label, record in info.items():
                    a, b = mutations(top, s)[label]
                    self.assertEqual(text.count(a), 1)
                    self.assertEqual(record["source"], digest(text.replace(a, b).encode()))
                    k, phase, pin = FAULTS[top][label]
                    row = samples[k-1]
                    value = row["before" if phase == "before" else "expect"][pin]
                    failed = record["failures"]
                    self.assertEqual(set(failed), {"interpreter", "orc"})
                    self.assertEqual(failed["interpreter"], failed["orc"])
                    detail = re.search(rf"E_MISMATCH: sample {k} phase={phase} signal={pin} "
                                       rf"expected={value} actual=(\d+) inputs=(\{{.*?\}}) in {top} ", failed["orc"])
                    self.assertIsNotNone(detail, (s, name, label))
                    self.assertNotEqual(int(detail[1]), value)
                    self.assertEqual(json.loads(detail[2]), row["inputs"])

    def test_state_and_cost(self):
        for top, p, name in self.cases:
            regs = (dict(full=1, result=p[-1]+4, quiet=1) if top == "Peak"
                    else dict(phase=2, active=p[-1]))
            cost = {}
            for s in STYLES:
                row = self.full["results"][s][name]
                graph = row["graph"]
                children = (6 if s == "ordinary" else p[0]-1) if top == "Peak" else 0
                self.assertEqual(graph["instances"], children)
                self.assertEqual(graph["definitions"], 1+bool(children))
                self.assertEqual(graph["registers"], regs)
                self.assertEqual(set(row["sources"]), {"v", "sv", "rtlil", "gates"})
                self.assertEqual(row["hardware"].keys(), row["sources"].keys())
                for fmt, hw in row["hardware"].items():
                    self.assertEqual(hw["source"], row["sources"][fmt])
                    self.assertGreater(hw["bytes"], 0)
                    self.assertGreater(hw["depth"], 0)
                    self.assertFalse(any("LATCH" in t for t in hw["cells"]))
                    ff = sum(n for t, n in hw["cells"].items() if "DFF" in t)
                    self.assertEqual(ff, sum(regs.values()))
                    self.assertEqual(hw["ff"], ff)
                    self.assertEqual(hw["combinational"], sum(hw["cells"].values())-ff)
                    cost[s, fmt] = (hw["combinational"], hw["depth"])
                self.assertEqual(cost[s, "v"], cost[s, "sv"])
                self.assertEqual(cost[s, "v"], cost[s, "rtlil"])
            self.assertEqual(cost["native", "gates"], cost["ordinary", "gates"])
            if name in {"Peak-2-3", "Peak-3-5"}:
                self.assertTrue(all(a < b for a, b in zip(cost["native", "v"], cost["ordinary", "v"])))
            else:
                self.assertEqual(cost["native", "v"], cost["ordinary", "v"])

    def test_each_lane_and_direction_exercised(self):
        for n, w in CASES["Peak"]:
            maximum = 2**w-1
            samples = rows("Peak", (n, w))[1:]
            hits = {(i["src_values"], i["src_limit"]) for row in samples
                    if (i := row["inputs"])["src_valid"] and row["before"]["src_ready"] and not i["rst"]}
            for lane in range(n):
                for bound in (maximum-1, maximum):
                    self.assertIn((maximum << (lane*w), bound), hits)
            self.assertIn((((1 << (n*w))-1), maximum), hits)
        for (w,) in CASES["Interlock"]:
            samples = rows("Interlock", (w,))[1:]
            hits = set()
            blocked = set()
            for row in samples:
                a, b, i = row["before"], row["expect"], row["inputs"]
                self.assertFalse((b["lines"] >> w) and (b["lines"] % (1 << w)))
                if i["rst"] or not i["cmd_valid"]:
                    continue
                if a["cmd_ready"]:
                    hits.add((i["cmd_negative"], i["cmd_mask"], i["inhibit"], i["trip"]))
                else:
                    blocked.add((a["state_code"], i["cmd_negative"]))
                    self.assertEqual((b["state_code"], b["lines"]), (0, 0))
            self.assertEqual(blocked, {(1, 1), (2, 0)})
            for lane in range(w):
                bit = 1 << lane
                for neg in (0, 1):
                    for inhibit, trip in ((0, 0), (bit, 0), (0, bit)):
                        self.assertIn((neg, bit, inhibit, trip), hits)
