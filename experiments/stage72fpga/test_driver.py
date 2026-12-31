"""No external EDA tools required."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import tarfile
import unittest

from . import HERE, digest, load, save
from .__main__ import receipt
from .audit import paths
from .evidence import inputs


class Contracts(unittest.TestCase):
    def test_pinned_oracles(self):
        self.assertEqual(len(inputs()), 6)
        history = load(HERE.parent / "r8/results.json")["cases"]
        self.assertEqual(history["paused"]["firmware"], history["handoff"]["firmware"])
        self.assertEqual(history["handoff"]["uart"]["io_edges"] - history["paused"]["uart"]["io_edges"], 600)

    def test_package_fingerprint_does_not_hide_changed_compiler(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            package, test = root / "xumi-linux-x86_64.tar.gz", root / "xumi"
            test.write_bytes(b"candidate bytes")
            with tarfile.open(package, "w:gz") as stream:
                stream.add(test, "xumi")
            good = digest(test)
            receipt_path = root / "report.json"
            report = dict(commit="a"*64, sha256=digest(package), compiler=good, channel="test", version="test")
            save(receipt_path, report)
            self.assertEqual(receipt(receipt_path, good), report)
            with self.assertRaisesRegex(ValueError, "different package"):
                receipt(receipt_path, "0"*64)
            other = sha256(b"different bytes").hexdigest()
            save(receipt_path, dict(report, compiler=other))
            with self.assertRaisesRegex(ValueError, "packaged xumi"):
                receipt(receipt_path, other)

    def test_no_slack_for_unqualified_paths(self):
        a, b = dict(cell="x", port="Q"), dict(cell="y", port="D")
        steps = [{"from": a, "to": a, "type": "clk-to-q", "delay": 0.5},
                 {"from": a, "to": b, "type": "routing", "net": "data", "delay": 1.25},
                 {"from": b, "to": b, "type": "setup", "delay": 0.25}]
        nets = {"core": {"bits": [1]}, "data": {"bits": [2]}}
        cells = {"x": {"connections": {"CLK": [1], "Q": [2]}},
                 "y": {"connections": {"CLK": [1], "D": [2]}}}
        top = dict(cells=cells, netnames=nets)
        main, async_pin = "posedge core", "<async>"
        pairs = [(main, main), (main, async_pin), (async_pin, main)]
        report = {"fmax": {"core": {"constraint": 25, "achieved": 500}},
                  "critical_paths": [{"from": src, "to": dst, "path": steps} for src, dst in pairs]}
        timing = paths(report, top, dict(core=25))
        self.assertEqual(timing["checked"]["core"]["slack_ps"], 38000)
        self.assertEqual(list(timing["unqualified_ps"].values()), [2000, 2000])
        bad = deepcopy(report)
        bad["critical_paths"].pop()
        with self.assertRaisesRegex(ValueError, "incomplete clock"):
            paths(bad, top, dict(core=25))
        with self.assertRaisesRegex(ValueError, "inconsistent frequency"):
            paths(report, top, dict(core=12.5))
        cells["y"]["connections"]["D"] = [3]
        with self.assertRaisesRegex(ValueError, "wrong routed net"):
            paths(report, top, dict(core=25))
        cells["y"]["connections"]["CLK"] = [3]
        with self.assertRaisesRegex(ValueError, "wrong domain"):
            paths(report, top, dict(core=25))
