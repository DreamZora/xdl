"""Offline checks of independent transactions, invalidation and archived coverage."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from ..evidence import read_bytes
from ..stage6a.oracle import vectors_text
from ..stage7d.measure import digest
from . import REVISION
from .__main__ import ARCHIVE, projects
from .raster import audit, mask_case
from .runner import FAULTS, materialize


class Reuse(TestCase):
    def test_archive_matches_the_recorded_run(self):
        self.assertEqual(ARCHIVE.read_bytes(), read_bytes(REVISION, "experiments/stage46g/results.json"))

    def test_inputs_and_backends(self):
        report = json.loads(ARCHIVE.read_text())
        runs = report["runs"]
        self.assertEqual(set(runs), {top+"."+v for _, top, v in projects()})
        for suite, top, variant in projects():
            key = top+"."+variant
            with self.subTest(key), TemporaryDirectory() as temp:
                work = Path(temp)
                case, _, _, links, stats, fault = materialize(work, suite, top, variant)
                row = runs[key]
                src = {str(p.relative_to(work)): digest(p) for p in work.rglob("*.xdl")}
                expected = sha256(json.dumps(src, sort_keys=True).encode()).hexdigest()
                self.assertEqual(row["project"], expected)
                self.assertEqual(row["vectors"], sha256(vectors_text(case).encode()).hexdigest())
                self.assertEqual(row["vectors"], runs[top+".base"]["vectors"])
                self.assertEqual(row["edges"], len(case.vectors))
                self.assertEqual(stats, report["coverage"][top])
                self.assertEqual(bool(row["instances"]), variant != "base")
                self.assertEqual(set(row["hardware"]), {"sv", "v", "rtlil", "gates"})
                self.assertEqual(row["interpreter"], list(fault) if fault else "passed")
                self.assertEqual(row["orc"], "memory_rejected" if top in ("VideoEdge", "EdgeMask")
                                 else row["interpreter"])
                for cost in row["hardware"].values():
                    if fault:
                        i, phase, pin, want, got = FAULTS[top, variant][-1]
                        self.assertEqual(case.vectors[i-1][1 if phase == "after" else 2][pin], want)
                        self.assertNotEqual(want, got)
                        self.assertEqual(cost, list(fault))
                    elif links:
                        self.assertEqual(cost["paths"], 0)

    def test_both_orders_and_reset(self):
        items = json.loads(ARCHIVE.read_text())["coverage"]
        for row in (items["AxiBridge"], items["AxiDevice"], *items["Fabric"].values()):
            self.assertTrue(all(row["handshake_order"].values()))
            self.assertGreater(row["cancelled"]["write"], 0)
        self.assertEqual(items["AxiLoop"], {"accepted": 17, "delivered": 16, "effects": 7})
        self.assertEqual(items["VideoEdge"]["outputs"], 150)

    def test_independent_consumers(self):
        _, stats = mask_case()
        self.assertEqual(stats["frames_gray"], 10)
        self.assertEqual(stats["frames_mask"], 10)
        self.assertEqual(stats["pairs"]+stats["drop_levels"], stats["limit"])
        for side in ("gray", "mask"):
            self.assertEqual(stats[side]+stats["drop_"+side], stats["pairs"])
            self.assertGreater(stats["tail_stall_"+side], 0)
        for key in ("point_wait", "level_wait", "skid_full", "join_replace_both",
                    "fork_replace", "drop_points", "drop_levels", "drop_gray", "drop_mask"):
            self.assertGreater(stats[key], 0, key)

    def test_reject_changed_and_lost_copy(self):
        case, _ = mask_case()
        for side, key in (("gray", "gray"), ("mask", "mask_out")):
            rows = deepcopy(case.vectors)
            for x, _, b in reversed(rows):
                if b["valid_"+side] and x["ready_"+side]:
                    b[key] ^= 1
                    break
            with self.assertRaises(ValueError):
                audit(rows)
            b["valid_"+side] = 0
            with self.assertRaises(ValueError):
                audit(rows)
