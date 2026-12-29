"""Recompute both public input sets and validate the archived source edits."""

import json
from pathlib import Path
from unittest import TestCase

from ..legacy_release import source
from ..stage5.runner import edit
from ..stage7d.measure import digest
from ..stage8b.hardware.runner import TARGETS
from .__main__ import fingerprint
from .cases import HERE, ROOT, corpus, edits, fault_edit, graph


def migrated_source(name, path):
    relative = (HERE / name / path).resolve().relative_to(ROOT)
    return source(relative)


class Migration(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE / "results.json").read_text())

    def test_original_inputs(self):
        for name in ("fir", "video"):
            case = self.report[name]
            data = corpus(name)
            self.assertEqual(case["corpus"], data.details)
            self.assertEqual(case["original"], case["baseline"])
            for key in ("events", "sim", "signature", "register_bits"):
                self.assertEqual(case["original"][key], case["migrated"][key])
            self.assertEqual(case["migrated"]["edits"], edits(data))
            self.assertEqual(case["migrated"]["manifest"], digest(HERE / name / "xdl.toml"))
            self.assertEqual(case["migrated"]["restored"], "reused")
            self.assertEqual(set(case["migrated"]["errors"]), {"E_IMPORT", "E_TYPE"})

    def test_all_implementations(self):
        for name in ("fir", "video"):
            data = corpus(name)
            for group in ("original", "migrated"):
                migrated = group == "migrated"
                case = self.report[name][group]
                children = graph(name, migrated)[data.case.top]
                paths = {data.case.top: data.case.top}
                paths.update({f"{data.case.top}.{k}": v for k, v in children.items()})
                self.assertEqual(case["paths"], paths)
                for path, sha in case["sources"].items():
                    src = migrated_source(name, path) if migrated else ROOT / next(
                        f for f in data.sources if Path(f).name == path)
                    self.assertEqual(digest(src), sha)
                self.assertEqual(set(case["hardware"]), set(TARGETS))
                for record in case["hardware"].values():
                    self.assertEqual(record["samples"], len(data.rows))
                    self.assertGreaterEqual(record["cells"], record["flops"])
                    self.assertGreater(record["flops"], 0)

    def test_faults(self):
        stale = set()
        for name in ("fir", "video"):
            data = corpus(name)
            for group in ("original", "migrated"):
                migrated = group == "migrated"
                faults = self.report[name][group]["faults"]
                self.assertEqual(set(faults), set(data.faults))
                for key, record in faults.items():
                    src, old, new, expected = fault_edit(data, key, migrated)
                    self.assertEqual(expected, tuple(record["first"]))
                    self.assertEqual(src, Path(record["file"]).name)
                    file = migrated_source(name, record["file"]) if migrated else ROOT / next(
                        f for f in data.sources if Path(f).name == src)
                    self.assertEqual(record["source_sha256"], fingerprint(edit(file.read_text(), old, new)))
                    if migrated:
                        self.assertEqual(set(record["hardware"]), set(TARGETS))
                        for target, entry in record["hardware"].items():
                            self.assertEqual(entry["samples"], expected[0])
                            removed = ["n", "s"] if key == "gradient" and target in ("sv", "v") else []
                            self.assertEqual(entry.get("optimized_out", []), removed)
                    else:
                        self.assertNotIn("hardware", record)
                    if record.get("stale_lock") == "E_LOCK":
                        stale.add(key)
        self.assertEqual(stale, {"round_half_up", "bleed", "lost_pixel", "drift", "stall"})
