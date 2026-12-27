"""Recover input, sample, rejection and pin digests from the independent reference."""
import json
import unittest

from ..stage39c.hardware import expected
from ..stage45ai.hardware import FORMATS
from . import HERE, TASKS, WIDTHS
from .grade import digest, submission
from .oracle import aligned, corrupt, design, original, packet, vectors


def stimulus(rows):
    return digest("".join(json.dumps(r, sort_keys=True)+"\n" for r in rows))


def trace(rows):
    values = [dict(before=r.get("before"), after=r["expect"], sample=n+1)
              for n, r in enumerate(rows)]
    values.append(dict(status="ok", engine="interpreter", samples=len(rows), checked=len(rows)))
    return digest("".join(json.dumps(r, sort_keys=True, separators=(",", ":"))+"\n" for r in values))


def outputs(kind, w, rows):
    held, prev = 0, None
    for row in rows:
        pins = row["inputs"]
        if kind == "a":
            if pins["rst"]:
                held = 0
            elif pins["take"]:
                held = aligned(pins["data_in"], pins["distance"], pins["right"], w)
            yield dict(value=held)
        else:
            active = not pins["rst"] and prev is not None
            yield dict(done=int(active), packet=packet(prev, w) if active else 0)
            prev = pins if pins["valid"] and not pins["rst"] else None


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE/"results.json").read_bytes())

    def test_independent_drafts(self):
        self.assertEqual(set(self.report["answers"]), set(TASKS))
        self.assertEqual(set(self.report["templates"]), set(TASKS))
        self.assertEqual({k: v[:8] for k, v in self.report["compilers"].items()},
                         {"baseline": "bee3e368", "candidate": "a385123b"})
        starts = []
        for name in TASKS:
            path = HERE/"answers"/name/"first"
            starts.append(int((path/"start").read_text()))
            self.assertEqual([p.name for p in path.parent.iterdir()], ["first"])
            self.assertEqual(list(self.report["answers"][name]), ["first"])
            first = self.report["answers"][name]["first"]
            for key, value in submission(name, path, 300).items():
                self.assertEqual(first[key], value)
            self.assertTrue(first["within_budget"] and first["method"] and first["passed"])
            self.assertFalse(first["extra"])
            self.assertEqual(first["public"], dict(exit=0, diagnostic=""))
            if name.endswith("explicit"):
                self.assertTrue(first["unchanged"])
                self.assertEqual(first["public"], first["baseline"])
            else:
                self.assertEqual(first["baseline"]["exit"], 1)
                self.assertIn("E_CALL", first["baseline"]["diagnostic"])
            self.assertEqual(set(first["cases"]), set(map(str, WIDTHS)))
        self.assertEqual(starts, sorted(set(starts)))

    def check_rejection(self, record, rows, observations):
        self.assertEqual(record["vectors"], stimulus(rows))
        for n, (row, actual) in enumerate(zip(rows, observations, strict=True), 1):
            for pin, val in row["expect"].items():
                if val != actual[pin]:
                    error = (f"E_MISMATCH: sample {n} phase=after signal={pin} "
                             f"expected={val} actual={actual[pin]} ")
                    self.assertIn(error, record["error"])
                    return
        self.fail("expected observable fault")

    def test_original_and_mutations(self):
        for name in TASKS:
            for w in WIDTHS:
                kind = name[0]
                rows, _ = vectors(kind, w)
                old = original(kind, rows, w)
                start = self.report["templates"][name][str(w)]
                self.assertEqual(start["original"], dict(trace=trace(old), vectors=stimulus(old)))
                self.check_rejection(start["unmodified"], rows, (r["expect"] for r in old))
                faults = self.report["answers"][name]["first"]["cases"][str(w)]["faults"]
                changes = dict(corrupt(kind, rows))
                self.assertEqual(changes.keys(), faults.keys())
                for key, changed in changes.items():
                    self.check_rejection(faults[key], changed, outputs(kind, w, changed))

    def test_observations_and_cost(self):
        for name in TASKS:
            kind = name[0]
            for w in WIDTHS:
                rows, hits = vectors(kind, w)
                a = self.report["answers"][name]["first"]["cases"][str(w)]
                self.assertTrue(a["passed"])
                self.assertEqual(a["cycles"], len(rows))
                self.assertEqual(a["coverage"], hits)
                self.assertEqual(a["vectors"], stimulus(rows))
                self.assertEqual(a["trace"], trace(rows))
                self.assertEqual(a["state"], w if kind == "a" else 2*w+21)
                self.assertEqual(set(a["hardware"]), set(FORMATS))
                pins = digest("\n".join(expected(design(kind, w), rows))+"\n")
                cost = {"a-explicit": 10*w-16, "a-short": 11*w,
                        "b-explicit": 7*w-4, "b-short": 6*w+2}
                for hw in a["hardware"].values():
                    self.assertEqual(hw["trace"], pins)
                    self.assertEqual(hw["ff"], w if kind == "a" else 2*w+15)
                    self.assertEqual(hw["combinational"], cost[name])

    def test_mapped_topology(self):
        depth = json.loads((HERE/"depth.json").read_bytes())
        self.assertEqual(set(depth), set(TASKS))
        for task in TASKS:
            cases = self.report["answers"][task]["first"]["cases"]
            self.assertEqual(set(depth[task]), set(cases))
            for w, formats in depth[task].items():
                self.assertEqual(set(formats), set(FORMATS))
                for fmt, record in formats.items():
                    hw = cases[w]["hardware"][fmt]
                    expected = {"a-explicit": 9, "a-short": 6, "b-explicit": 7, "b-short": 7}
                    self.assertEqual(record["depth"], expected[task])
                    cells = record["cells"]
                    self.assertEqual(sum(cells.values()), hw["combinational"]+hw["ff"])
                    self.assertEqual(sum(v for k, v in cells.items() if "DFF" in k), hw["ff"])
                    if task == "a-explicit":
                        self.assertEqual(cells.get("$_AND_", 0), int(w)-1 if fmt == "gates" else 0)
                    if task == "b-short":
                        self.assertEqual(cells["$_OR_"], 2 if fmt == "gates" else 1)
