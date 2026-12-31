import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from experiments.example_history import ROOT as SNAPSHOT

from . import fixture
from xdl_tools.assist import assess, Diagnostic, differences


XDL = Path(os.getenv("XDL", "target/release/xdl")).resolve()
ROOT = Path(__file__).resolve().parents[2]


class Consistency(unittest.TestCase):
    def test_disagreement(self):
        row = dict(inputs={}, expect={"pin": 1})
        trace = [dict(sample=1, before=None, after=dict(pin=0)),
                 dict(engine="interpreter", status="ok", checked=0, samples=1)]
        with self.assertRaisesRegex(ValueError, "checked and unchecked"):
            differences([row], dict(trace=trace), dict(ok=True, trace=trace))
        with self.assertRaisesRegex(ValueError, "completion"):
            differences([row], dict(trace=trace[:-1]), dict(ok=True, trace=trace))


@unittest.skipUnless(XDL.is_file(), "build target/release/xdl or set XDL")
class Queries(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_width_and_siblings(self):
        r = assess(XDL, SNAPSHOT / "examples/imports/AlarmPanel.xdl", params=dict(W=9),
                   path="AlarmPanel.supply.flags.held", sample=3, bit=7)
        q = r["query"]
        self.assertEqual(q["parameters"]["W"], 9)
        self.assertEqual(q["source"]["library"], "Alerts")
        self.assertFalse(q["source"]["public"])
        self.assertEqual(len(q["other_instances"]), 1)
        self.assertEqual({o["bits"] for o in q["possible_outputs"]}, {"0x80"})
        self.assertEqual(len({o["path"] for o in q["possible_outputs"]}), 1)

    def test_in_memory_and_replay(self):
        args, patches = fixture(self.root, "last")
        bundle = self.root/"failure.json"
        result = assess(XDL, **args, replace=patches, capture=bundle)
        self.assertTrue(result["reproduced"])
        self.assertEqual(result["candidate"]["differences"], 0)
        self.assertEqual(result["simulation"]["differences"], 92)
        self.assertEqual(result["simulation"], assess(XDL, **args)["simulation"])
        args["top"].write_text("changed")
        bad = subprocess.run([XDL, "--replay-bundle", bundle, "--verify-files"],
                             capture_output=True, timeout=15)
        self.assertNotEqual(bad.returncode, 0)
        self.assertEqual(json.loads(bad.stdout)["diagnostic"]["code"], "E_STALE")

    def test_fewer_differences_can_hide_new_failures(self):
        args, patches = fixture(self.root, "last")
        patch = self.root/"Cursor.xdl"
        report = assess(XDL, **args, replace={patch: patches[patch]})["candidate"]
        self.assertEqual(report["resolved"]["count"], 92)
        self.assertEqual(report["introduced"]["count"], 14)
        self.assertEqual(report["first"]["phase"], "before")

    def test_multi_line_and_limit(self):
        args, _ = fixture(self.root, "mask")
        result = assess(XDL, **args, witnesses=1)["simulation"]
        self.assertEqual(result["differences"], 8)
        self.assertGreater(result["omitted_groups"], 0)
        self.assertEqual(result["possible_drivers"]["Store.lane.select_out"]["expression_lines"], [6, 7])
        self.assertIn("limit", assess(XDL, **args, limit=1)["simulation"]["witnesses"][0]["stops"])

    def test_diagnostics_and_no_overwrite(self):
        args, _ = fixture(self.root, "sign")
        saved = args["top"].read_bytes()
        with self.assertRaises(FileExistsError):
            assess(XDL, **args, capture=args["top"])
        self.assertEqual(args["top"].read_bytes(), saved)
        invalid = self.root/"broken.xdl"
        invalid.write_text("not a module")
        with self.assertRaises(Diagnostic) as err:
            assess(XDL, **args, replace={args["top"]: invalid})
        self.assertNotEqual(err.exception.detail["code"], "E_MISMATCH")
        with self.assertRaisesRegex(ValueError, "project source"):
            assess(XDL, **args, replace={invalid: args["top"]})
        args["sim"].write_text('{"inputs":{},"inputs":{}}\n')
        with self.assertRaisesRegex(ValueError, "duplicate"):
            assess(XDL, **args)

    def test_cli_status(self):
        args, patches = fixture(self.root, "bus")
        cmd = ["python3", "-m", "xdl_tools.assist", args["top"], "--compiler", XDL, "--sim", args["sim"]]
        for lib in args["libs"]:
            cmd.extend(["--lib", lib])
        for expected, extra in [(1, []), (0, [s for p, v in patches.items() for s in ("--replace", f"{p}={v}")]),
                                (2, ["--path", "wrong"])]:
            r = subprocess.run(cmd+extra, capture_output=True, timeout=30, cwd=ROOT)
            self.assertEqual(r.returncode, expected, r.stderr)
            self.assertEqual(json.loads(r.stdout)["format"], "xdl-assist-v1")
