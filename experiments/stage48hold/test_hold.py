"""Replay sealed inputs and check trace hashes without rebuilding a compiler."""
import json
import unittest

from ..stage8a.tracking import DIRECT, FORMATS
from ..syntax.check import packed
from . import FAULTS, FILE, GROUPS, HERE, SEAL, case, checksum, events, fault_at, sealed, source
from .__main__ import encode
from .proof import script


class Strips(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE / "results.json").read_bytes())
        cls.designs = {g: case(g) for g in GROUPS}

    def test_seal_and_first_attempt(self):
        first = sealed()
        self.assertEqual(first["freeze"], "5f6656414363980dcb426857aac57c2305f25779b459ead24fbafb6b4435b96d")
        self.assertEqual(self.report["seal"], SEAL)
        for g, design in self.designs.items():
            cycles = [dict(inputs=p, before=b, expect=a) for p, a, b in design.vectors]
            cycles[0].pop("before")
            for name, binary in self.report["builds"].items():
                entry = first["runs"][f"{g}-{name}"]
                self.assertEqual(entry["compiler"], binary)
                self.assertEqual(entry["inputs"], checksum(encode(cycles).encode()))
                self.assertEqual(entry["count"], len(cycles))
                self.assertEqual(entry["status"], 1)
                self.assertIn("E_RESET: reset used as data", entry["error"])
            refusals = self.report["cases"][str(g)]["refusals"]
            for key, code in (("zero", "E_PARAM"), ("inline", "E_SYNTAX"),
                              ("implicit", "E_TARGET"), ("orc", "E_TARGET")):
                self.assertIn(code, refusals[key])
        for expr in ("shl(dots, offset)", "shr(dots, offset)", "sar(dots, offset)",
                     "repeat(phase, G)", "repeat(polarity, W)"):
            for parent in (HERE / "first", HERE):
                self.assertEqual((parent / FILE).read_text().count(expr), 1)

    def test_coverage(self):
        for g, design in self.designs.items():
            accepted = [p for p, _, b in design.vectors if b["available"] and p["offer"]]
            for right, ext in ((0, 0), (1, 0), (1, 1)):
                self.assertEqual({p["offset"] for p in accepted if (p["right"], p["extend"]) == (right, ext)},
                                 set(range(2 ** design.inputs["offset"])))
            self.assertEqual(len({(p["phase"], p["polarity"]) for p in accepted}), 16)
            for i, (p, a, b) in enumerate(design.vectors):
                if p["rst"] or p["cancel"]:
                    self.assertEqual(a, dict(available=0, present=0, pins=0))
                    self.assertEqual(a, b)
                if b["present"] and not p["take"]:
                    self.assertEqual(a, b)
                if p["offer"] and not (b["available"] or p["rst"] or p["cancel"]):
                    following = design.vectors[i+1][0]
                    self.assertTrue(all(p[k] == following[k] for k in p if k not in ("take", "rst", "cancel")))
            self.assertFalse(design.vectors[-1][1]["present"])

    def test_software_and_hardware_observations(self):
        self.assertEqual(set(self.report["cases"]), set(map(str, GROUPS)))
        for g, design in self.designs.items():
            runs = self.report["cases"][str(g)]["runs"]
            self.assertEqual(set(runs), {"candidate", "explicit", *FAULTS})
            all_records = events(design)
            for mode, result in runs.items():
                with self.subTest(groups=g, mode=mode):
                    text = source(g, mode)
                    self.assertEqual(result["source"], checksum(text.encode()))
                    self.assertEqual((result["bytes"], result["lines"]),
                                     (len(text.encode()), len(text.splitlines())))
                    fault = fault_at(design, mode)
                    count = 2*fault[0] if fault else len(all_records)
                    self.assertEqual(result["events"], count)
                    views = [r["expect"] for r in all_records[:count]]
                    trace = [dict(after=row, event=i) for i, row in enumerate(views, 1)]
                    if fault:
                        _, _, pin, want, got = fault
                        self.assertEqual(result["fault"], list(fault))
                        trace.pop()
                        views[-1] = dict(views[-1], **{pin: got})
                        self.assertIn(f"E_MISMATCH: event {count} signal={pin} expected={want} actual={got}",
                                      result["engine"]["error"])
                    else:
                        self.assertFalse(result["engine"]["error"])
                        trace.append(dict(checked=count, engine="interpreter", events=count, status="ok"))
                    expected = "".join(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n"
                                       for row in trace)
                    self.assertEqual(result["engine"]["trace"], checksum(expected.encode()))
                    self.assertEqual(set(result["hardware"]), set(FORMATS))
                    expected = "".join(packed(design.outputs, view) + "\n" for view in views)
                    for evidence in result["hardware"].values():
                        self.assertEqual(evidence["events"], count)
                        self.assertEqual(evidence["observations"], checksum(expected.encode()))
                        self.assertEqual(evidence["flops"], 3*g+1)
                        if not fault:
                            self.assertEqual((evidence["combinational"], evidence["depth"]),
                                             {1: (44, 7), 5: (268, 9), 8: (483, 10), 23: (1706, 12)}[g])

    def test_equivalence_uses_actual_outputs(self):
        report = json.loads((HERE / "proof.json").read_bytes())
        self.assertEqual(report["compiler"], self.report["builds"]["interpreter"])
        self.assertEqual(report["yosys"], self.report["tools"]["yosys"])
        for g in GROUPS:
            for target in DIRECT:
                proof = report["proofs"][f"{g}-{target}"]
                runs = self.report["cases"][str(g)]["runs"]
                for mode in ("explicit", "candidate", "extend"):
                    row = proof[mode]
                    self.assertEqual(row["sha256"], runs[mode]["hardware"][target]["sha256"])
                    if mode != "explicit":
                        fault = mode == "extend"
                        self.assertEqual(row["script"], checksum(script(fault).encode()))
                        self.assertEqual(row["outcome"],
                                         "model found: FAIL!" if fault else "no model found: SUCCESS!")
