"""Check transitive ownership and changes between actual compiler invocations."""
import os
from pathlib import Path
from shutil import copytree
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from xumi_tools.wiring import read_contract
from xumi_tools.wiring.check import exports, verify

from . import HERE

EXE = Path(os.environ.get("XUMI", "target/release/xumi")).resolve()


@unittest.skipUnless(EXE.is_file(), "build xumi or set XUMI")
class ImportChecks(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        copytree(HERE / "fresh/lib", self.root / "lib")
        self.top = self.root / "inspection.xum"
        text = (HERE / "fresh/inspection.xum").read_text()
        self.top.write_text(text.replace("import plant.quality",
                                         'import quality from "lib/plant/quality.xum"'))

    def test_explicit_path_import_and_same_width_error(self):
        spec, layouts = read_contract(HERE / "fresh/wiring.json")
        # An unkeyed library's identity comes from its declaration.
        spec["instances"] = dict.fromkeys(spec["instances"], "quality$$first_fault")
        report = verify(spec, layouts, *exports(EXE, self.top))
        self.assertEqual(set(report["sources"]), {str(p) for p in self.root.rglob("*.xum")})
        self.assertEqual(len(report["checked"]), 33)
        self.top.write_text(self.top.read_text().replace("west.code", "east.code"))
        with self.assertRaisesRegex(ValueError, r"expected inspection.west.code .*got inspection.east.code"):
            verify(spec, layouts, *exports(EXE, self.top))

    def test_private_relative_member_changes_after_ir(self):
        copytree(HERE / "scope", self.root / "scope")
        top = self.root / "scope/Monitor.xum"
        top.write_text(top.read_text().replace("import demo.devices",
                                               'import devices from "demo/devices.xum"'))
        helper = self.root / "scope/demo/in_range.xum"
        original = helper.read_text()
        run = subprocess.run

        def edit_after_ir(command, **kwargs):
            self.assertEqual(command[0], EXE)
            result = run(command, **kwargs)
            if command[-1] == "ir":
                helper.write_text(original.replace("x<upper", "x<=upper"))
            return result

        with patch("xumi_tools.wiring.check.subprocess.run", side_effect=edit_after_ir):
            with self.assertRaisesRegex(ValueError, "sources: changed while compiling"):
                exports(EXE, top)
        self.assertNotEqual(helper.read_text(), original)
        helper.write_text(original)
        _, mapping = exports(EXE, top)
        self.assertIn(str(helper), mapping["sources"])
