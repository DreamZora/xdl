"""Miniature N4 exercise using the shared export, mapping, packing and vvp calls."""
from functools import partial
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from experiments.n4a.hardware import bench, build
from xumi_tools.process import checked, dependencies, replay
from xumi_tools.process.vvp import plugins


SOURCE = """module PollSoc(in clk: clock, in rst: bit, in scan: bit, in scan_addr: uint[2],
                           out value: bit) {
    sync rising(clk) reset high(rst) {
        reg q: bit = 0
        next q = bit_at(scan_addr, 0)
        drive value = q
    }
}"""


@unittest.skipUnless(sys.platform == "linux" and os.environ.get("XUMI_COMPILER") and
                     all(shutil.which(k) for k in ("iverilog", "vvp", "yosys", "/usr/bin/time")),
                     "requires Linux, XUMI_COMPILER, GNU time, Icarus and Yosys")
class Hardware(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = root = Path(tmp.name)
        self.records = root / "records"
        self.compiler = Path(os.environ["XUMI_COMPILER"]).resolve(strict=True)
        self.stage = root / "project"
        self.stage.mkdir()
        (self.stage / "PollSoc.xum").write_text(SOURCE)
        ports = SimpleNamespace(name="PollSoc", inputs=dict(clk=1, rst=1, scan=1, scan_addr=2),
                                outputs=dict(value=1), vectors=[
                                    (dict(rst=1, scan=0, scan_addr=0), dict(value=0), None),
                                    (dict(rst=0, scan=0, scan_addr=1), dict(value=1), dict(value=0)),
                                    (dict(rst=0, scan=0, scan_addr=2), dict(value=0), dict(value=1)),
                                ])
        self.trace = bench.freeze(root, ports)
        tool = partial(checked, records=self.records)
        for module in (build, bench):
            mock = patch.object(module, "tool", tool)
            mock.start()
            self.addCleanup(mock.stop)

    def emit(self, target):
        build.build(self.stage, self.root / target, self.compiler, ["PollSoc.xum"], target)

    def test_four_formats(self):
        for target in ("sv", "v", "rtlil", "gates"):
            with self.subTest(target=target):
                self.emit(target)
                if target == "gates":
                    build.gate_replay(self.root, target, "raw", self.trace, guard=False)
                else:
                    bench.branch(self.root, target, "raw", self.trace)
                build.gate_replay(self.root, target, "mapped", self.trace)
                self.assertEqual(list(self.records.iterdir()), [])

    def test_same_failed_pin_and_trace(self):
        (self.stage / "PollSoc.xum").write_text(SOURCE.replace("scan_addr, 0", "scan_addr, 1"))
        self.emit("v")
        with self.assertRaisesRegex(ValueError, "sample 2 after value: expected 1, got 0"):
            bench.branch(self.root, "v", "raw", self.trace)
        record, = self.records.iterdir()
        self.assertEqual((record / "inputs/trace.hex").read_bytes(), (self.root / "trace.hex").read_bytes())
        request = json.loads((record / "request.json").read_bytes())
        self.assertEqual(request["inputs"].keys(), {"sim", "trace.hex", "tb.v", "input.v"})
        self.assertEqual(request["dependencies"], dependencies(plugins(record / "inputs/sim")))
        self.assertTrue(request["sample_resources"])
        repeated = replay(record)
        self.assertIn("peak_rss_kib", repeated.report["resources"])
        self.assertEqual(repeated.status, "invalid_output")
        self.assertEqual(repeated.log("stdout").strip(), "FAIL 2 after 1 0")
