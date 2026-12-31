"""Recompute test inputs and challenge the cache-specific structural checks."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ...example_history import ROOT as HISTORY
from .__main__ import FAULTS, payload, r7, suite, vectors_text
from .system import PROFILE, TARGETS, digest, inputs, prepare


HERE = Path(__file__).resolve().parent


class Evidence(unittest.TestCase):
    def test_distinct_payload_flops(self):
        top = dict(cells={}, netnames={})
        for i, slot in enumerate(("i0", "i1", "d0", "d1")):
            bits = list(range(128*i, 128*(i+1)))
            top["netnames"][f"{slot}.words"] = dict(bits=bits)
            for bit in bits:
                top["cells"][bit] = dict(type="$_DFF_P_", connections=dict(Q=[bit]))
        self.assertEqual(payload(top), 512)
        for duplicate in (0, 511):
            top["netnames"]["d1.words"]["bits"][7] = duplicate
            with self.assertRaisesRegex(ValueError, r"d1\.words"):
                payload(top)

    def test_cache_archive(self):
        record = json.loads((HERE/"results.json").read_bytes())
        case, groups = suite()
        self.assertEqual(record["groups"], groups)
        self.assertEqual(sum(groups.values()), 631)
        self.assertEqual(record["vectors_sha256"], sha256(vectors_text(case).encode()).hexdigest())
        self.assertEqual(record["mapping"]["sources"],
                         {Path(p).name: digest(HISTORY / p) for p in r7.ARCHIVED_SOURCES})
        self.assertEqual(set(record["hardware"]), set(TARGETS))
        for target, stats in record["hardware"].items():
            self.assertEqual(stats["payload_bits"], 512)
            self.assertEqual(sum(stats["path"]["gates"].values()), stats["depth"])
            self.assertGreater(record["mapping"]["locations"][target], 0)
        for name, (_, _, _, diff) in FAULTS.items():
            fault = record["faults"][name]
            self.assertEqual(fault["first_difference"], list(diff))
            self.assertEqual(set(fault["hardware"]), set(TARGETS))
            index, phase, pin, expected, got = diff
            self.assertEqual((phase, got), ("after", 0))
            self.assertEqual(next((i, row[pin]) for i, (_, row, _) in enumerate(case.vectors, 1)
                                  if row[pin]), (index, expected))

    def test_soc_archive_and_guard(self):
        record = json.loads((HERE/"soc.json").read_bytes())
        self.assertEqual(set(record["targets"]), set(TARGETS))
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            case = prepare(work, "handoff", PROFILE, source_root=HISTORY)
            for key, value in inputs(work, case).items():
                self.assertEqual(record["inputs"][key], value)
            # Corrupt a guard word on both sides of one scan edge.
            _, post, pre = case.rows[case.samples+1]
            post["probe_ram"] ^= 1
            pre["probe_ram"] ^= 1
            with self.assertRaisesRegex(ValueError, "guard"):
                inputs(work, case)


if __name__ == "__main__":
    unittest.main()
