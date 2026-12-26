from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import LICENSE, SOURCES, manifest, materialize, synchronous


class Conversion(unittest.TestCase):
    def test_materialize(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp) / "generated"
            paths = materialize(directory)
            self.assertEqual(paths, materialize(directory))
            self.assertEqual(paths[0].name, "TinyTpu.xdl")
            self.assertEqual(len(paths), 7)
            self.assertEqual(LICENSE.read_bytes(), (directory / LICENSE.name).read_bytes())
            report = manifest(directory)
            for source, out in zip(SOURCES, paths, strict=True):
                files = report[source.name]
                self.assertEqual(files["original_sha256"] == files["generated_sha256"],
                                 source.name == "Mul8.xdl")
                self.assertEqual(files["lines"], len(source.read_bytes().splitlines()))
                if source.name != "Mul8.xdl":
                    self.assertIn("sync rising(clk) reset high(rst)", out.read_text())
                    self.assertNotIn("rst_n", out.read_text())

    def test_source_changes_must_be_reviewed(self):
        original = SOURCES[0].read_text()
        for text in (original.replace("rising", "falling"), original.replace("sync core", "sync x"),
                     original + "rst_n", original * 2):
            with self.assertRaises(ValueError):
                synchronous(text)

    def test_no_overwrite(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "TinyTpu.xdl").write_text("edited")
            with self.assertRaises(ValueError):
                materialize(work)
            self.assertEqual((work / "TinyTpu.xdl").read_text(), "edited")
