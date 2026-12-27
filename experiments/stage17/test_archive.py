"""Audit the checked-in replay evidence without an installed compiler or HDL tools."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..stage5.runner import edit
from . import HERE, SAMPLES, TARGETS, original
from .__main__ import compare
from .check import checked_rows, sources
from .migrate import replace


class Archive(unittest.TestCase):
    historical = True
    archive = HERE / "results.json"

    @classmethod
    def setUpClass(cls):
        cls.old = json.loads((HERE / "baseline.json").read_text())
        cls.new = json.loads(cls.archive.read_text())

    def test_paired_projects(self):
        self.assertEqual(self.old["compiler"], self.new["baseline"])
        self.assertNotEqual(self.new["compiler"], self.new["baseline"])
        self.assertEqual(self.old["tools"], self.new["tools"])
        self.assertEqual(self.old["original"], self.new["original"])
        compare(self.old["original"], self.new["original"], migrated=False)
        compare(self.new["original"], self.new["trial"], migrated=True)

    def test_real_sources_and_vectors(self):
        for top, count in SAMPLES.items():
            with self.subTest(top=top), TemporaryDirectory() as folder:
                work = Path(folder)
                case = original(work, top)
                self.assertEqual(len(case.rows), count)
                text = checked_rows(case, case.rows)
                for arm in ("original", "trial"):
                    entry = self.new[arm][top]
                    changes = replace(top, work, case, historical=self.historical) if arm == "trial" else None
                    self.assertEqual(changes, entry["migration"])
                    self.assertEqual(sources(work), entry["sources"])
                    self.assertEqual(sha256(text.encode()).hexdigest(), entry["vectors"])
                    self.assertEqual(entry["outputs"], case.outputs)
                    self.assertEqual(entry["inputs"], dict(clk=1, **case.inputs))
                    for target in TARGETS:
                        hw = entry["hardware"][target]
                        self.assertGreater(hw["cells"], hw["flops"])
                        self.assertGreater(hw["flops"], 0)
                        self.assertGreater(hw["bytes"], 0)
                        self.assertRegex(hw["sha256"], r"^[0-9a-f]{64}$")
                    for key, (file, old, new, first) in case.faults.items():
                        fault = entry["faults"][key]
                        self.assertEqual(fault["first"], list(first))
                        self.assertEqual(fault["file"], file)
                        source = (work / file).read_text()
                        self.assertNotEqual(source, edit(source, old, new))
                        self.assertEqual(fault["line"], source[:source.index(old)].count("\n") + 1)
                        self.assertIsNotNone(fault["trace"]["driver_line"])
                        self.assertNotIn("limit", fault["trace"]["stopped"])

    def test_r8_recovery(self):
        self.assertEqual(self.old["r8"], self.new["r8"])
        data = self.new["r8"]
        self.assertEqual(data["edits"], 8)
        self.assertEqual(set(data["events"]), {"handoff", "off", "paused"})
        self.assertEqual(len(set(data["events"].values())), 3)
        self.assertEqual([x["rejected"] for x in data["faults"]], ["E_CDC", "E_MISMATCH"])
        event = data["faults"][1]["event"]
        self.assertEqual((event["index"], event["signal"], event["expected"], event["actual"]),
                         (32, "insn", 9271, 111))

    def test_incomplete_evidence_is_not_a_match(self):
        for key in ("pins", "inputs", "hardware", "faults", "migration"):
            new = deepcopy(self.new["trial"])
            new["Fabric"][key] = {}
            with self.subTest(key=key), self.assertRaises(ValueError):
                compare(self.new["original"], new, migrated=True)

    def test_idle_pin_required(self):
        with TemporaryDirectory() as tmp:
            case = original(Path(tmp), "Fabric")
            self.assertEqual(case.rows[5][1]["present"], 1)
            self.assertEqual(case.rows[5][1].pop("item1"), 0)
            with self.assertRaisesRegex(ValueError, "incomplete pin"):
                checked_rows(case, case.rows)


class UpdatedArchive(Archive):
    historical = False
    archive = HERE.parent / "narrow_fix/current17.json"
