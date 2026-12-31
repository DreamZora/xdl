"""Tie the protocol guard to the checked stage 64 flow and digital replay."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.coverage import decode
from ..stage64flow import DUT, export, reference
from ..stage64flow.reset import stimulus
from ..stage64map.reset import expected
from . import HERE, bind, inspect
from .matrix import probes, short


class Matrix(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = decode((HERE/"results.json").read_bytes())
        cls.map = decode((HERE.parent/"stage64map/results.json").read_bytes())
        cls.physical = decode((HERE.parent/"stage64map/reset.json").read_bytes())

    def test_normal_observations(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            events, counts = reference()
            export(path, events)
            with (path/"vectors.jsonl").open("rb") as stream:
                stats = inspect(stream)
        self.assertEqual(stats, self.archive["normal"])
        self.assertEqual(stats["events"], 13052)
        self.assertEqual((stats["resets"], stats["staggered"]), (8, 8))
        self.assertEqual((stats["masked_tx"], stats["masked_rx"]), (3, 1))
        self.assertEqual((stats["accepted"], stats["delivered"], stats["outstanding"]), (168, 149, 0))
        self.assertEqual(stats["canceled"], counts["cancel_queued"] + counts["cancel_flight"])
        self.assertEqual(self.archive["views"], {k: v["inputs"] for k, v in self.map["views"].items()})

    def test_missing_or_stale_evidence(self):
        stats = self.archive["normal"]
        for view in self.map["views"].values():
            report = dict(view, format="xumi-replay-v1", top=DUT.top, outputs=DUT.outputs,
                          events=13052, warmup=0, first=None, mismatches=0, functional_replay="passed")
            self.assertEqual(bind(stats, report), view["inputs"])
            for key, value in (("checked", 13051), ("warmup", 1), ("binding", "unchecked"),
                               ("mismatches", False), ("functional_replay", "failed"),
                               ("clocks", {}), ("pins", {}), ("outputs", {"ready": 1}),
                               ("inputs", dict(view["inputs"], vectors="0"*64))):
                with self.assertRaises(ValueError, msg=key):
                    bind(stats, dict(report, **{key: value}))

    def test_even_and_odd_reset(self):
        result = {}
        for count, side, name in probes():
            phantom = side != "both" and count == 1
            data = b"".join((json.dumps(dict(inputs=row, expect=expected((n+1)//3-1, count, side, phantom)))
                             + "\n").encode() for n, row in enumerate(stimulus(count, side), 1))
            result[name] = short(count, side, data, self.physical[name])
        self.assertEqual(self.archive["probes"], result)
        self.assertEqual(sum(case["events"] for case in result.values()), 486)
        self.assertEqual(sum(c["status"] == "passed" for c in result.values()), 2)
        self.assertEqual(sorted(c["event"] for c in result.values() if c["status"] == "failed"),
                         [34, 34, 64, 64])
