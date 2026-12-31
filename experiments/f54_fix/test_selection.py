"""Current trial library on the static 1.0.0 executable and its optional LLVM build."""
import json
import unittest

from ..holdout import original
from . import HERE, audit, audit_patch, read


class Coding(unittest.TestCase):
    def setUp(self):
        self.report = read(HERE / "results.json.gz")
        self.programs = json.loads((HERE.parent / "release/build.json").read_bytes())["programs"]

    def check(self):
        return audit(self.report, original(HERE.parent / "stdlib"), self.programs["static"], self.programs["orc"])

    def test_both_catalogs(self):
        summaries = self.check()
        self.assertEqual(set(summaries), {"std.coding", "native.coding"})
        for key, row in summaries.items():
            self.assertEqual(row, dict(hardware=344, rows=37932, recovered=19146, smaller=254, shorter=137))
            cases = self.report["runs"][key]["cases"]
            self.assertEqual(len(cases), 87)
            self.assertEqual(sum(r["known"] for r in cases.values()), 3692)
            self.assertEqual(sum(r["known"] for r in cases.values() if r["orc"] == "checked"), 3596)
            self.assertEqual(sum(r["invalid"] for r in cases.values()), 855)

    def test_bad_valid_trace_or_unobserved_output(self):
        case = self.report["runs"]["std.coding"]["cases"]["Decode-3"]
        case["events"]["lost"]["valid"] = {"bits": 1}
        with self.assertRaisesRegex(ValueError, "Decode-3"):
            self.check()
        case["events"]["lost"].clear()
        del case["hardware"]["sv"]
        with self.assertRaisesRegex(ValueError, "Decode-3"):
            self.check()

    def test_cost_growth_cannot_be_averaged_away(self):
        case = self.report["runs"]["native.coding"]["cases"]["Select-3x2"]
        case["hardware"]["v"]["cost"]["combinational"] += 10
        with self.assertRaisesRegex(ValueError, "Select-3x2"):
            self.check()

    def test_mask_controls(self):
        old = self.report["masks"]
        self.assertEqual(sum(r["events"] for m in old.values() for r in m.values()), 28776)
        self.assertEqual(sum(r["lost"] for m in old.values() for r in m.values()), 16684)
        old["XMux"]["3"]["lost"] = 0
        with self.assertRaisesRegex(ValueError, "masks"):
            self.check()

    def test_upgrade_private_and_rollback(self):
        data = json.loads((HERE / "locks.json").read_bytes())
        self.assertEqual(data["compiler"], self.report["compiler"])
        self.assertEqual(data["source"], self.report["source"])
        self.assertEqual(set(data["keys"]), {"native", "std"})
        modes = {a + "-" + b: "E_LOCK" for a in ("default", "locked") for b in ("hot", "cold")}
        member = ["imports", "stdlib/std/XIndexValid.xdl"]
        for key, check in data["keys"].items():
            before, after = check["official"], check["trial"]
            self.assertEqual(before["trace"], after["trace"])
            self.assertEqual(after["trace"]["checked"], 256)
            self.assertEqual(before["outputs"]["signature"], after["outputs"]["signature"])
            self.assertNotEqual(before["outputs"]["ir"], after["outputs"]["ir"])
            self.assertNotEqual(before["lock"], after["lock"])
            changed = member if key == "std" else ["imports", "stdlib/native/coding.xdl", "sha256"]
            self.assertEqual(check["stale"], {
                "upgrade": dict(changed=changed, modes=modes),
                "private": dict(changed=member + ["sha256"], modes=modes),
                "downgrade": dict(changed=changed, modes=modes),
            })


class Patch(unittest.TestCase):
    compiler = "a6eafa8abd91c293bc47568f4f3124fe3b624c3bc5cbc20b98e69a73cff69d34"
    orc = "5030c046b8f8c4a9c8b5b0986095d9719f8a136894a6ff91c539be5a43549145"

    def test_replay_and_locks_match_the_prior_controls(self):
        summary = audit_patch(self.compiler, self.orc)
        self.assertEqual(summary["std.coding"], summary["native.coding"])
        self.assertEqual(summary["std.coding"]["recovered"], 19146)

    def test_wrong_build_or_engine(self):
        unflushed = ("435753679542f7fb3eb21c759107b3742413fc41352154c8e3b70876067e2e4f",
                     "cabe213820000de6dbe8291155c6d72e129da559abd77da32e6ec37cd1178e66")
        for pair in (unflushed, (self.orc, self.compiler), (self.compiler, self.compiler),
                     (read(HERE / "results.json.gz")["compiler"], self.orc)):
            with self.subTest(pair), self.assertRaises(ValueError):
                audit_patch(*pair)
