"""A locked project's image bindings must survive original and draft replay."""
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.assist import assess, Diagnostic, digest
from xumi_tools.project import build, ProjectError


XUMI = Path(os.getenv("XUMI", "target/release/xumi")).resolve()
ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(XUMI.is_file(), "build target/release/xumi or set XUMI")
class ProjectImages(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.top = self.root/"xumi.toml"

    def test_rom_identity_and_staleness(self):
        for name in ("rom.xum", "rom.jsonl", "rom.hex", "xumi.toml", "xumi.lock"):
            shutil.copyfile(ROOT/"examples/storage"/name, self.root/name)
        image = self.root/"rom.hex"
        args = dict(events=self.root/"rom.jsonl", path="q", sample=2)
        report = assess(XUMI, self.top, **args)
        self.assertEqual(report["simulation"]["differences"], 0)
        self.assertEqual(report["images"], {"CODE": dict(path="rom.hex", sha256=digest(image))})
        boundary = report["query"]["rows"][-1]["boundary"]
        self.assertEqual((boundary["image"], boundary["init"]["line"]), ("CODE", 3))
        old = self.root/"baseline.json"
        old.write_text(json.dumps(report))
        with self.assertRaisesRegex(ValueError, "project source"):
            assess(XUMI, self.top, replace={image: image}, **args)
        image.write_text("0A\nA5\nFF\n")
        with self.assertRaises(ProjectError) as error:
            assess(XUMI, self.top, **args)
        self.assertEqual(error.exception.code, "E_LOCK")
        build(self.top, XUMI, events=True, write_lock=True)
        with self.assertRaises(Diagnostic) as error:
            assess(XUMI, self.top, baseline=old, **args)
        self.assertEqual(error.exception.detail["code"], "E_STALE")

    def test_overlay_cannot_use_parent_image(self):
        shutil.copytree(ROOT/"experiments/stage31editor/fixture", self.root, dirs_exist_ok=True)
        build(self.top, XUMI, write_lock=True)
        events = self.root/"events.jsonl"
        events.write_text('{"inputs":{"clk":0,"rst":0,"addr":1},"expect":{"code":2,"data":3}}\n')
        leaf = self.root/"table/Table.xum"
        draft = self.root/"draft.xum"
        draft.write_text(leaf.read_text().replace("init DATA", "init CODE"))
        reply = assess(XUMI, self.top, events=events, path="data")
        self.assertEqual(reply["images"]["DATA"]["path"], "table/data words.mem")
        self.assertEqual(reply["simulation"]["differences"], 0)
        # The three words of CODE individually fit Table. Only the package check can reject this.
        with self.assertRaises(ProjectError) as error:
            assess(XUMI, self.top, events=events, replace={leaf: draft})
        self.assertEqual(error.exception.code, "E_IMAGE")
        self.assertEqual(error.exception.context["unit"], "table")

    def test_captured_mismatch_replays_without_the_image_on_disk(self):
        shutil.copytree(ROOT/"experiments/stage31editor/fixture", self.root, dirs_exist_ok=True)
        build(self.top, XUMI, write_lock=True)
        events = self.root/"events.jsonl"
        events.write_text('{"inputs":{"clk":0,"rst":0,"addr":1},"expect":{"code":2,"data":0}}\n')
        bundle = self.root/"bundle.json"
        reply = assess(XUMI, self.top, events=events, capture=bundle)
        self.assertTrue(reply["reproduced"])
        self.assertEqual(reply["diagnostic"]["code"], "E_MISMATCH")
        (self.root/"code.hex").unlink()
        (self.root/"table/data words.mem").unlink()
        reproduced = subprocess.check_output([XUMI, "--replay-bundle", bundle], cwd=self.root)
        self.assertEqual(json.loads(reproduced)["diagnostic"], reply["diagnostic"])
