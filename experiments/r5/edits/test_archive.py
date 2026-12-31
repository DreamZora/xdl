"""Recreate all inputs and expected edits without launching xumi or EDA tools."""
import json
from pathlib import Path
import unittest

from ..hardware import BASELINE
from . import diff, fingerprint, rebuild, sources
from ...stage7d.long_session import encode
from .__main__ import ORDER, project
from .checks import FAULTS, inject


class TestArchive(unittest.TestCase):
    def test_session(self):
        report = json.loads(Path(__file__).with_name("results.json").read_text())
        legacy = json.loads(BASELINE.read_text())["projects"]
        self.assertEqual(set(report["projects"]), set(ORDER))
        self.assertEqual([s["project"] for s in report["steps"]], list(ORDER))
        self.assertEqual(set(report["faults"]), {"axi-irq", "ahb-irq"})
        previous, known, graphs = {}, {}, {}
        for step in report["steps"]:
            label = step["project"]
            self.assertEqual(step["restored"], label in known)
            if label not in known:
                case, files, events = project(label)
                known[label], graphs[label] = files, case.graph
                result = report["projects"][label]
                self.assertEqual(result["events_sha256"], events)
                self.assertEqual(result["samples"], case.samples)
                self.assertEqual(result["manifest_sha256"], fingerprint(files["project.json"]))
                self.assertEqual(result["vectors_sha256"], fingerprint(files["vectors.jsonl"]))
                hashes = {k: fingerprint(v) for k, v in sources(files).items()}
                self.assertEqual(result["structure"]["sources_sha256"], fingerprint(encode(hashes)))
                self.assertEqual(result["images"], {k: fingerprint(files[k.lower()+".hex"])
                                                    for k in ("CODE", "DATA")})
                if label.startswith("axi-"):
                    baseline = legacy["r6a2/"+case.profile]
                    for ext in ("v", "sv"):
                        self.assertEqual(result["outputs"][ext], baseline[ext]["sha256"])
                else:
                    self.assertEqual(diff(previous, files), report["axi_to_ahb"])
                if case.profile == "irq":
                    self.assertEqual(set(report["faults"][label]), set(FAULTS))
                    for fault, info in report["faults"][label].items():
                        line = inject(files, fault)["Mcu.xdl"].splitlines()[info["edited_line"]-1]
                        self.assertIn(FAULTS[fault][1], line)
                        if fault == "width":
                            self.assertEqual(info["code"], "E_TYPE")
                            self.assertEqual(info["repair_rebuilt"], [])
                        else:
                            self.assertEqual(info["code"], "E_MISMATCH")
                            self.assertEqual(info["repair_rebuilt"], ["Mcu", "NativeMcu"])
                            post = case.rows[info["sample"]-1][1]
                            self.assertEqual(info["expected"], post[info["signal"]])
                            self.assertNotEqual(info["actual"], info["expected"])
            if previous:
                key = "CODE" if sources(previous) == sources(known[label]) else "sources"
                self.assertEqual(step["rejected"], dict(map=key, rtl=["sv", "v"]))
            changed = rebuild(previous, known[label], graphs[label])
            self.assertEqual(step["rebuilt"], sorted(changed))
            self.assertEqual(step["reused"], len(graphs[label])-len(changed))
            previous = known[label]
