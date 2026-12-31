"""Offline reconstruction of fixtures, plans and recovery records."""
from hashlib import sha256
import json
import unittest

from ..evidence import read_json
from ..holdout import RECORDED
from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text
from ..stage46b.runner import MEMBERS
from ..stage78lang.replay import digest, fingerprint
from ..stage80select import HERE as SELECT
from ..stage80select.checked import LIBRARY
from . import ARMS, CORDIC_SHIFT, GROUP, HERE, cases, faults, hierarchy, source

FORMATS = {"sv", "v", "rtlil", "gates"}


def checksum(text):
    return sha256(text.encode()).hexdigest()


def expected_files(top, arm, text):
    files = {top+".xdl": checksum(text)}
    if top == "Cordic":
        files[CORDIC_SHIFT.name] = digest(CORDIC_SHIFT)
    if arm != "explicit":
        frozen = read_json(RECORDED, "experiments/stage83build/rc2/release.json")["sha256"]
        for name in ("coding", *MEMBERS):
            path = f"stdlib/std/{name}.xdl"
            files[path] = frozen[path]
    if arm.startswith("dual-"):
        for path in (LIBRARY/"checked").glob("*.xdl"):
            actual = LIBRARY/"dual"/path.name if path.stem == "IndexValid" else path
            files["trial/checked/"+path.name] = digest(actual)
    return fingerprint(files)


class RoundTwo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE/"results.json").read_bytes())
        cls.records = cls.report["projects"]
        cls.examples = {case.name: (case, info) for case, info in cases()}

    def test_suite(self):
        prior = json.loads((SELECT/"results.json").read_bytes())
        for key in ("tools", "identity"):
            self.assertEqual(self.report[key], prior[key])
        self.assertEqual(self.records.keys(), self.examples.keys())
        old = json.loads((GROUP/"results.json").read_bytes())["cases"]
        for top, (case, info) in self.examples.items():
            entry = self.records[top]
            self.assertEqual(entry["samples"], len(case.vectors))
            self.assertEqual(entry["coverage"], info)
            self.assertEqual(entry["vectors"], checksum(vectors_text(case)))
            self.assertEqual(entry["vectors"], old[top+"/explicit"]["vectors"])
            self.assertEqual(entry["arms"].keys(), set(ARMS))
        self.assertEqual(self.records["Cordic"]["coverage"]["aborted_steps"], [0, 7, 15])
        self.assertEqual(self.records["Lane32"]["coverage"]["aligned"], 140)

    def check_run(self, top, arm, text, row, status):
        self.assertEqual(row["source"], checksum(text))
        self.assertEqual(row["files"], expected_files(top, arm, text))
        self.assertEqual(row["engines"], dict(interpreter=status, orc=status))
        self.assertEqual(row["outputs"].keys(), FORMATS)
        self.assertEqual(row["cost"].keys(), FORMATS)
        self.assertEqual(row["widths"].keys(), hierarchy(top, arm).keys())
        self.assertEqual(row["max_width"], max(row["widths"].values()))
        for sha in [*row["outputs"].values(), row["netmap"]]:
            self.assertRegex(sha, "^[0-9a-f]{64}$")

    def test_isolation(self):
        expected = {
            "Lane32": [(32, 0), (48, 2), (66, 2), (66, 4), (48, 6), (66, 4), (66, 10)],
            "Cordic": [(24, 2), (120, 7), (66, 4), (120, 9), (120, 17), (66, 6), (120, 21)],
        }
        for top, shapes in expected.items():
            self.assertEqual(source(top, "std-both"), (GROUP/(top+".xdl")).read_text())
            for arm, shape in zip(ARMS, shapes, strict=True):
                text = source(top, arm)
                if arm.startswith("dual-"):
                    original = source(top, arm.replace("dual-", "std-"))
                    self.assertEqual(text, edit(original, "std.coding", "checked.select"))
                self.assertEqual("C.XMux" in text, arm.endswith(("mux", "both")))
                self.assertEqual("C.XOneHotDecode" in text, arm.endswith(("decode", "both")))
                self.assertNotIn(".valid", text)
                row = self.records[top]["arms"][arm]["baseline"]
                self.check_run(top, arm, text, row, "passed")
                self.assertEqual((row["max_width"], row["instances"]), shape)
                self.assertEqual({cost["flops"] for cost in row["cost"].values()},
                                 {self.examples[top][0].state_bits})

    def test_faults(self):
        counts = {}
        for top, (case, _) in self.examples.items():
            for arm in ARMS:
                record = self.records[top]["arms"][arm]
                events = record["faults"]
                self.assertEqual(events.keys(), dict(faults(top, arm)).keys())
                good = record["baseline"]
                for label, (old, new, diff) in faults(top, arm):
                    counts[label] = counts.get(label, 0)+1
                    failure = events[label]
                    self.assertEqual(failure["difference"], list(diff))
                    n, phase, pin, want, got = diff
                    self.assertEqual(phase, "after")
                    self.assertEqual(want, case.vectors[n-1][1][pin])
                    self.assertNotEqual(want, got)
                    self.assertIn("E_STALE_MAP", failure["stale"])
                    self.assertIn(top+".xdl", failure["stale"])
                    bad = failure["faulty"]
                    self.check_run(top, arm, edit(source(top, arm), old, new), bad, "detected")
                    self.assertNotEqual(bad["netmap"], good["netmap"])
                    for fmt in FORMATS:
                        self.assertNotEqual(bad["outputs"][fmt], good["outputs"][fmt])
                    self.assertEqual(failure["recovery"], fingerprint(good))
        self.assertEqual(counts, dict(bytes=2, halves=2, lane=2, column=2, row=2, axis=2))

    def test_costs(self):
        # SV, V and word RTLIL were run separately. Pairs are cells/depth.
        values = {
            "Lane32": [(316, 9, 316, 9), (316, 9, 316, 9), (311, 9, 311, 9), (311, 9, 311, 9)],
            "Cordic": [(1161, 30, 903, 34), (1147, 26, 886, 31),
                       (1156, 30, 898, 34), (1142, 26, 881, 31)],
        }
        for top, expected in values.items():
            for arm, (cells, depth, gates, levels) in zip(ARMS, expected+expected[1:], strict=True):
                measured = self.records[top]["arms"][arm]["baseline"]["cost"]
                for fmt, cost in measured.items():
                    self.assertEqual((cost["combinational"], cost["depth"]),
                                     (gates, levels) if fmt == "gates" else (cells, depth))
        self.assertEqual(digest(HERE/"results.json"),
                         "3b0036ba5c3e215ec1ead9d29dfe5b1e410e40f6cf515c6f9f099a4866687f6f")
