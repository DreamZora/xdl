"""Recompute sealed expectations, all traces, known RC2 losses and invalidation offline."""
import contextlib
import gzip
from hashlib import sha256
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ...stage78lang.replay import fingerprint
from ...stage80extend import FORMATS
from .. import BASE, ORIGINAL, prepare_snapshot
from . import EDGES, HERE, MANIFEST, ORACLE, ROWS, compare, drafts, judge, measure
from .__main__ import bench, follow_up, validate


def load(name):
    return json.loads(gzip.decompress((HERE/(name+".json.gz")).read_bytes()))


class TestExposure(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load("results")
        cls.control = load("valid")
        cls.cost = load("cost")
        cls.sources = drafts()
        with TemporaryDirectory() as tmp:
            cls.hashes = prepare_snapshot(ORIGINAL, Path(tmp)/"lib")

    def test_seal_and_binding(self):
        self.assertEqual(len(ROWS), 48)
        self.assertEqual(EDGES, list(range(5, 48, 2)))
        self.assertEqual(set(self.data["runs"]), set(self.sources))
        self.assertEqual(set(self.control["runs"]), {
            "select.rc2", "select.direct", "decode.rc2", "decode.direct"})
        receipt = HERE.parents[1]/"stage83build/rc2/results.json"
        builds = json.loads(receipt.read_bytes())["builds"][0]["programs"]
        for archive in (self.data, self.control):
            self.assertEqual(archive["tools"]["compiler"], builds["static"])
            self.assertEqual(archive["tools"]["orc"], builds["orc"])
            self.assertEqual(archive["seal"], MANIFEST)
            self.assertEqual(archive["vectors"], fingerprint(ROWS))
            self.assertEqual(archive["oracle"], fingerprint(ORACLE))
            self.assertEqual(archive["bench"], fingerprint(bench()))
            for arm, run in archive["runs"].items():
                mode = arm.split(".")[0]
                text = self.sources[mode]
                if archive is self.control:
                    text = follow_up(text, mode)
                self.assertEqual(run["source"], text)
                hashes = BASE if arm.endswith(".rc2") else self.hashes
                files = run["graph"]["files"]
                self.assertEqual("lib/std/XIndexValid.xdl" in files,
                                 mode != "explicit" and hashes is self.hashes)
                self.assertEqual(len(files), 0 if mode == "explicit" else
                                 11 if hashes is BASE else 12)
                for name, digest in files.items():
                    self.assertEqual(digest, hashes[name.removeprefix("lib/")])

    def test_frozen_trajectories(self):
        for arm, run in self.data["runs"].items():
            self.assertEqual(set(run["cases"]), {"normal", *judge.FAULTS})
            self.assertEqual(run["judge"].splitlines()[0], "48 events agree")
            for fault, record in run["cases"].items():
                text = run["source"]
                if fault != "normal":
                    text = judge.inject(text, fault)
                self.assertEqual(record["source"], sha256(text.encode()).hexdigest())
                validate(arm, fault, record)
                self.assertEqual(set(record["hardware"]), set(FORMATS))
                for fmt, hw in record["hardware"].items():
                    cost = hw["cost"]
                    self.assertEqual(cost["flops"], 2)
                    self.assertEqual(sum(cost["cells"].values()), cost["combinational"]+2)
                    if fault == "normal":
                        self.assertEqual(cost["combinational"], 76 if arm == "decode" else 77)
                        self.assertEqual(cost["depth"], 4 if arm == "select" else 5)
                        if fmt == "sv":
                            self.assertEqual(hw["sha256"], self.cost["results"][arm]["sv"])

    def test_supplement_separate(self):
        for arm, run in self.control["runs"].items():
            self.assertEqual(set(run["cases"]), {"normal"})
            normal = run["cases"]["normal"]
            self.assertEqual(normal["source"], sha256(run["source"].encode()).hexdigest())
            validate(arm, "normal", normal)
            for hw in normal["hardware"].values():
                self.assertEqual(hw["cost"]["flops"], 2)

    def test_incomplete_or_changed_trace(self):
        log = self.data["runs"]["explicit"]["cases"]["normal"]["hardware"]["sv"]["pre"]
        with self.assertRaises(ValueError):
            compare(log.split("\n", 1)[1], "normal")
        with self.assertRaises(ValueError):
            compare(log.replace("x", "z", 1), "normal")
        self.assertFalse(compare(log.replace("x", "0", 1), "normal")["matched"])
        self.assertFalse(compare(log, "hole")["matched"])

    def test_edit_cost(self):
        self.assertEqual(self.cost["xdl"], self.data["tools"]["compiler"])
        with contextlib.redirect_stdout(io.StringIO()):
            measure.report(self.cost)
