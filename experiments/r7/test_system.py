import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..example_history import ROOT as HISTORY
from ..stage7d.measure import digest
from . import run, system


class HandoffTest(unittest.TestCase):
    def test_archived_matrix(self):
        records = json.loads(Path(__file__).with_name("results.json").read_bytes())["records"]
        self.assertEqual(set(records), {f"{m}/{p}" for m, p in run.CASES})
        run.compare(records)
        for mode, profile in run.CASES:
            with self.subTest(mode=mode, profile=profile), TemporaryDirectory() as tmp:
                case = system.prepare(Path(tmp), mode, profile, source_root=HISTORY)
                expected = records[f"{mode}/{profile}"].copy()
                self.assertIn("E_TARGET: LLVM ORC does not support memory cells",
                              expected.pop("orc_rejection"))
                self.assertEqual(expected.pop("vectors_sha256"), digest(Path(tmp)/"vectors.jsonl"))
                self.assertEqual(expected.pop("project_sha256"), digest(Path(tmp)/"project.json"))
                self.assertEqual(expected.pop("rom_sha256"),
                                 run.sha256(run.generate.image(profile)).hexdigest())
                self.assertEqual(run.audit(case, mode, case.rows), expected)

    def test_bad_bridge_or_cpu_probe(self):
        with TemporaryDirectory() as tmp:
            case = system.prepare(Path(tmp), "handoff", "quiet")
            for trigger, key in (("lower_rsp_valid", "lower_rsp_data"), ("retire", "rd_data")):
                view = next(pre for _, _, pre in case.rows[1:] if pre[trigger])
                view[key] ^= 1
                with self.subTest(key=key), self.assertRaises(ValueError):
                    run.audit(case, "handoff", case.rows)
                view[key] ^= 1
