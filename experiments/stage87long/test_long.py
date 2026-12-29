"""Hold the cache, plan, stimulus and memory checks to independent oracles."""
from copy import deepcopy
import json
import unittest

from ..stage74 import digest
from ..stage83legacy import read
from . import HERE, START, STEPS, packet, vectors
from .__main__ import PROGRAMS, audit, identity, trend


class Model(unittest.TestCase):
    def test_preview_reset_and_wrap(self):
        sequence = list(vectors(0, 7, False))
        self.assertNotIn("before", sequence[0])
        self.assertEqual(sequence[0]["expect"], {"total": 7, "preview": 63})
        self.assertEqual(sequence[1]["before"], {"total": 7, "preview": 116})
        self.assertEqual(sequence[1]["expect"], {"total": 116, "preview": 225})
        self.assertEqual(sequence[2]["expect"]["total"], 22)
        self.assertEqual(sequence[4]["expect"]["total"], sequence[4]["before"]["total"])
        self.assertEqual(sequence[16]["expect"]["total"], 7)
        other = list(vectors(0, 7, True))
        self.assertEqual(other[1]["expect"]["total"], 154)

    def test_plan_and_snapshot_are_distinct(self):
        step = next(s for s in STEPS if s.name == "partial_again")
        self.assertEqual(step.branch, "ineligible")
        _, _, hot, cold = packet(1, step)
        self.assertTrue(json.loads(hot)["plan_reused"])
        self.assertFalse(json.loads(cold)["plan_reused"])
        self.assertEqual(START[-1].branch, "hit")
        self.assertFalse(json.loads(packet(0, START[-1])[2])["plan_reused"])

    def test_first_error(self):
        s = next(s for s in STEPS if s.name == "first_difference")
        _, files, hot, cold = packet(17, s)
        self.assertEqual(hot, cold)
        self.assertTrue(files["steps"].endswith(b"{broken\n"))
        msg = json.loads(hot)
        self.assertEqual(len(msg["trace"]), 18)
        d = msg["diagnostic"]
        self.assertEqual(d["secondary"]["line"], 19)
        self.assertEqual(d["event"]["signal"], "total")
        self.assertEqual(d["event"]["phase"], "before")
        self.assertEqual(d["event"]["actual"], msg["trace"][-1]["after"]["total"])


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.paired = {name: read(HERE/f"{name}.json.gz") for name in PROGRAMS}
        cls.isolated = read(HERE/"isolated.json.gz")

    def test_receipts_and_observations(self):
        for name, sha in {
            "86e": "3d759132f7266a25d3b5c44d333af858d1d7e7ab105ab5feaa3055058c4a2e53",
            "86f": "4304f7d481f24c5641426b7727f2bdf3d22a74bc2f3465a8d1f339d221634bb5",
            "rc2": "9aa2cf381c2b82a07b68955d9b9e414375ce7e0fc62e08c72fa6ac3b4a7971fc",
            "isolated": "463811df164013c3f4764618b06a26c6a5b0eb6ca1ee7b59d20fd7df9ac95b37",
        }.items():
            self.assertEqual(digest(HERE/f"{name}.json.gz"), sha)
        report = audit(self.paired, self.isolated)
        self.assertEqual(report["requests"], 2225)
        self.assertEqual(report["observed"], 59015)
        self.assertEqual(report["dispatch"], dict(cold=2, hit=910, ineligible=808, miss=505))
        self.assertEqual(report["outcomes"], dict(E_MISMATCH=101, E_VECTOR=101, E_NAME=102,
                                                 source=102, new_plan=809, plan_hit=1010))
        for prog in report["programs"].values():
            for run in prog.values():
                self.assertEqual(run["risks"], [])
                self.assertEqual(run["fds"], [3])

    def test_swapped_probe_or_executable(self):
        for key in ("probe", "compiler"):
            changed = dict(self.paired["86e"])
            changed[key] = self.paired["86f"][key]
            with self.assertRaises(ValueError):
                identity("86e", changed)

    def test_missing_reply_wrong_probe_or_cold_result(self):
        for key in ("dropped", "marker", "cold", "file", "paired"):
            trial = deepcopy(self.paired["86f"])
            if key == "dropped":
                trial["samples"].pop()
            elif key == "marker":
                trial["markers"][2][0] = "miss"
            else:
                trial["samples"][6]["hashes"][{"file": 1, "paired": 2, "cold": 3}[key]] = ""
            with self.subTest(key=key), self.assertRaises(ValueError):
                audit(self.paired | {"86f": trial}, self.isolated)

    def test_memory_risks_and_restarted_process(self):
        samples = deepcopy(self.isolated["86f"]["samples"])
        prior = samples[-1]["memory"].copy()
        for metric in ("private", "dirty", "pss", "rss", "peak"):
            samples[-1]["memory"][metric] += 2048
        self.assertEqual(trend(samples, split=True)["risks"], ["repaired"])
        samples[-1]["memory"] = dict(prior, fds=prior["fds"]+1)
        self.assertEqual(trend(samples, split=True)["risks"], ["repaired"])
        for field in ("pid", "start", "clean"):
            samples[-1]["memory"] = dict(prior, **{field: prior[field]+1})
            with self.assertRaises(ValueError):
                trend(samples, split=True)
