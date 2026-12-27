"""The archived text checks must never claim vendor coverage."""
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

from ..stage7d.measure import digest
from .xdc import ARCHIVE, PROBE, verify


class Xdc(unittest.TestCase):
    def test_text_only(self):
        report = json.loads((ARCHIVE/"report.json").read_bytes())
        self.assertEqual(report["vendor_coverage"], "unverified")
        self.assertEqual(report["stage"], "text")
        self.assertEqual(report["tcl_probe"], digest(PROBE))
        for name in ("base", "tight"):
            self.assertEqual(report["cases"][name]["sha256"], digest(ARCHIVE/f"{name}.xdc"))

    @unittest.skipUnless(shutil.which("tclsh"), "requires Tcl")
    def test_archived_commands(self):
        report = json.loads((ARCHIVE/"report.json").read_bytes())
        with TemporaryDirectory() as tmp:
            for name, period in (("base", 10), ("tight", 1)):
                path = Path(tmp)/f"{name}.xdc"
                shutil.copyfile(ARCHIVE/path.name, path)
                self.assertEqual(verify(path, period), report["cases"][name])
