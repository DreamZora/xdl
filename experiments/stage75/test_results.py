"""Check evidence coverage without rerunning the external tools."""

import json
from unittest import TestCase

from . import HERE, contracts, fingerprint, recheck, stored


class Evidence(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE / "results.json").read_bytes())
        cls.cases = cls.report["stored"]

    def test_full_run(self):
        report = self.report
        self.assertIs(report["short"], False)
        self.assertEqual(set(report["programs"]), {"compiler", "baseline", "orc"})
        self.assertTrue(all(len(h) == 64 for h in report["programs"].values()))
        # RC1 predates F47. Bind both implementations to separate evidence.
        headers = contracts()
        key = "std.bits.XMaskMerge"
        fixed = json.loads((HERE.parent / "stage78mask/after13.json").read_bytes())
        self.assertEqual(headers[key], ("stage13", fixed["files"]["trial/XMaskMerge.xdl"]))
        legacy = HERE.parent / "stage78mask/before/XMaskMerge.xdl"
        headers[key] = ("stage13", recheck.digest(legacy))
        self.assertEqual(report["public"]["headers"], fingerprint(headers))
        self.assertEqual(set(report["public"]["signatures"]), set(contracts()))
        self.assertEqual(set(report["suites"]), set(recheck.ALL))
        for name, summary in report["suites"].items():
            source = recheck.archive(name)
            self.assertEqual(recheck.digest(source), summary["reference"])
            data = json.loads(source.read_bytes())
            self.assertEqual(len(data.get("cases") or data.get("runs") or data["versions"]), summary["rows"])
        self.assertEqual(report["fft"], dict(historical=[1816, 1816, 1864, 1864], current=[1816]*4))

    def test_all_widths(self):
        detail = self.cases["minimum"]
        widths = detail["widths"]
        self.assertEqual(set(widths), {str(w) for w in range(1, 17)})
        for key, row in widths.items():
            width = int(key)
            expected = stored.buffer(width)
            self.assertEqual(fingerprint(stored.vectors_text(expected)), row["vectors"])
            self.assertEqual(stored.traffic(expected.vectors), detail["coverage"][key])
            self.assertEqual(set(row["costs"]), set(stored.FORMATS))
            for cost in row["costs"].values():
                self.assertEqual(cost, dict(combinational=3, depth=3, flops=width+1, ready_depth=1))
        self.assertEqual(detail["legacy"]["costs"], widths["8"]["costs"])
        self.assertEqual(detail["refused"], ["E_PARAM", "E_LIBRARY"])

    def test_domains(self):
        clip = self.cases["numeric"]
        fabric = self.cases["fabric"]
        for pair in (clip, fabric):
            self.assertEqual(pair["explicit"]["vectors"], pair["grouped"]["vectors"])
            self.assertEqual(set(pair["grouped"]["costs"]), set(stored.FORMATS))
        self.assertEqual(clip["grouped"]["samples"], 1218)
        self.assertEqual(clip["grouped"]["costs"], clip["explicit"]["costs"])
        self.assertEqual(fabric["unmasked"]["fault"], [6, "after", "item1", 0, 1041])
        for arm, cells in (("explicit", 146), ("grouped", 134), ("unmasked", 122)):
            for cost in fabric[arm]["costs"].values():
                self.assertEqual(cost, dict(flops=80, combinational=cells, depth=13))

    def test_preserved_trials(self):
        batch = self.cases["holdout"]
        self.assertEqual(batch["grouped"]["samples"], 685)
        self.assertEqual(batch["grouped"]["costs"], batch["original"]["costs"])
        self.assertEqual(batch["coverage"], stored.adapt.suite()[1])
        drafts = self.cases["drafts"]
        self.assertEqual(set(drafts), set(map(str, stored.WIDTHS)))
        for width, arms in drafts.items():
            self.assertEqual(set(arms), {"explicit", "original", "grouped"})
            for row in arms.values():
                self.assertEqual(row["samples"], 512)
                self.assertEqual(row["vectors"], arms["grouped"]["vectors"])
                self.assertEqual(row["costs"], arms["grouped"]["costs"])
                for cost in row["costs"].values():
                    self.assertEqual(cost["flops"], 4*(int(width)+1))
                    self.assertEqual(cost["ready_depth"], 4)
