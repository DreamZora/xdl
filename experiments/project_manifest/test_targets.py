"""The declaration loader is independent of compilers and target tools."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .__main__ import snapshot
from .targets import resolve

TARGET = '''version = 1
top = "Demo"
source = "demo.xum"
[tests]
test = "demo.jsonl"
[target]
device = "board.toml"
primitive = "cell.toml"
toolchain = "sta.toml"
'''


class Selection(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name) / "app"
        self.base.mkdir()
        self.manifest = self.write("xumi.toml", TARGET)
        self.write("demo.jsonl", "")
        self.write("demo.xum", "")
        self.write("cell.xum", "module Buffer")
        self.write("timing.lib", "library")
        self.board = self.package("device", "board", '''
[requires]
library = {path="library.toml", version="1.0.0"}
''')
        self.library = self.package("support", "library", '[files]\nmodel = "timing.lib"')
        self.package("primitive", "cell", 'libs = ["model"]\n[files]\nmodel = "cell.xum"')
        self.package("toolchain", "sta", '[config]\nbackend = "unused"')

    def write(self, name, text):
        path = self.base / name
        path.write_text(text)
        return path

    def package(self, kind, name, extra=""):
        return self.write(f"{name}.toml", f'''schema = 1
name = "{name}"
kind = "{kind}"
version = "1.0.0"
{extra}
''')

    def capture(self):
        with TemporaryDirectory() as tmp:
            work, inputs = snapshot(self.manifest, Path(tmp))
            self.assertFalse((work / "ignored").exists())
            self.assertEqual(resolve(work / "xumi.toml").lock(), inputs["target"])
            return inputs

    def test_relocation_order_isolation_and_implicit_libraries(self):
        before = self.capture()
        self.assertEqual(before["libs"], ["cell.xum"])
        self.write("ignored", "irrelevant")
        self.manifest.write_text(TARGET.replace('device = "board.toml"\n', '') + 'device = "board.toml"')
        self.assertEqual(before, self.capture())
        self.assertEqual(before["target"]["packages"]["board"]["requires"], {"library": "1.0.0"})

    def test_transitive_edits_and_frozen_identity(self):
        initial = resolve(self.manifest)
        first = self.capture()
        self.write("timing.lib", "new library")
        second = self.capture()
        self.assertEqual(initial.lock(), first["target"])
        self.assertNotEqual(initial.lock(), second["target"])
        self.assertEqual([k for k, v in second["digests"].items() if first["digests"][k] != v],
                         ["device"])
        self.write("cell.xum", "module EditedBuffer")
        third = self.capture()
        self.assertEqual({k for k, v in third["digests"].items() if second["digests"][k] != v},
                         {"primitive", "hardware"})

    def test_invalid_selections(self):
        board = self.board.read_text()
        for old, new, error in [
            ("schema = 1", "schema = true", "schema"),
            ("schema = 1", "schema = 2", "schema"),
            ("schema = 1", "extra = 3", "unknown package"),
            ('"device"', '"primitive"', "expected device"),
            ('"board"', '"cell"', "duplicate package"),
            ('version = "1.0.0"', 'version = "2"', "numeric"),
            ('version="1.0.0"', 'version="1.0.1"', "library@1.0.1"),
            ("library.toml", "board.toml", "cycle"),
            ("library.toml", "/tmp/package.toml", "relative"),
            ("[requires]", 'libs = ["missing"]\n[requires]', "libs"),
        ]:
            with self.subTest(new=new), self.assertRaisesRegex(ValueError, error):
                self.board.write_text(board.replace(old, new))
                resolve(self.manifest)
        self.board.write_text(board)
        self.write("xumi.toml", TARGET + 'other = "cell.toml"')
        with self.assertRaisesRegex(ValueError, "requires exactly"):
            resolve(self.manifest)
        self.write("xumi.toml", TARGET)
        self.library.unlink()
        with self.assertRaises(FileNotFoundError):
            resolve(self.manifest)
        self.package("support", "library")
        self.capture()


if __name__ == "__main__":
    unittest.main()
