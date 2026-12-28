from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..stage72 import archive, digest, install
from . import check_tree, crate_materials


class Inventory(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.kit = self.root / "kit"
        self.files = {"xdl": b"binary", "stdlib/std/word.xdl": b"module"}
        install(self.files, self.kit)
        self.source = self.root / "example-1"
        self.crate = self.root / "example-1.crate"
        contents = {"src/lib.rs": b"source", "LICENSE": b"notice"}
        install(contents, self.source)
        self.crate.write_bytes(archive({f"example-1/{k}": v for k, v in contents.items()}))
        self.expected = digest(self.crate.read_bytes())

    def test_kit(self):
        check_tree(self.kit, self.files)
        (self.kit / "xdl").chmod(0o644)
        with self.assertRaisesRegex(ValueError, "xdl"):
            check_tree(self.kit, self.files)

    def test_kit_extra(self):
        (self.kit / "compiler").write_bytes(b"extra")
        with self.assertRaisesRegex(ValueError, "file set"):
            check_tree(self.kit, self.files)

    def test_kit_symlink(self):
        real = self.root / "copy"
        real.write_bytes(self.files["xdl"])
        real.chmod(0o755)
        (self.kit / "xdl").unlink()
        (self.kit / "xdl").symlink_to(real)
        with self.assertRaisesRegex(ValueError, "xdl"):
            check_tree(self.kit, self.files)

    def test_locked_crate(self):
        self.assertEqual(crate_materials(self.crate, self.source, self.expected),
                         {"LICENSE": b"notice"})
        with self.assertRaisesRegex(ValueError, "crate digest"):
            crate_materials(self.crate, self.source, "ab" * 32)

    def test_changed_cache(self):
        (self.source / "src/lib.rs").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "lib.rs"):
            crate_materials(self.crate, self.source, self.expected)

    def test_untracked_cache(self):
        (self.source / "extra").write_bytes(b"new")
        with self.assertRaisesRegex(ValueError, "unpacked inventory"):
            crate_materials(self.crate, self.source, self.expected)
