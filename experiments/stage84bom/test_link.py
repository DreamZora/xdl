from pathlib import Path
import unittest

from . import TARGET, source_path
from .link import artifacts, sections


class LinkEvidence(unittest.TestCase):
    def test_candidate_documents(self):
        self.assertEqual(source_path("SUPPORT.md", "1.0.0-rc.1"), "experiments/stage72/SUPPORT.md")
        self.assertEqual(source_path("SUPPORT.md", "1.0.0-rc.2"), "experiments/stage83build/SUPPORT.md")
        self.assertEqual(source_path("START.md", "1.0.0-rc.2"), "experiments/stage72/START.md")

    def test_artifact_identity(self):
        target = Path("/out")
        def record(source, path):
            return dict(reason="compiler-artifact", package_id=source, filenames=[str(path)])

        product = target / TARGET / "libexample.rlib"
        rows = [record("local", target / TARGET / "libxdl.rlib"), record("v1", product),
                record("v2", target / "libexample.rlib"), dict(reason="other")]
        roles, archives = artifacts(rows, target, {"v1": "test@1", "v2": "test@2"}, "local")
        self.assertEqual(archives[product], "test@1")
        self.assertEqual(roles["test@2"], {"host"})
        with self.assertRaisesRegex(ValueError, "duplicate|libexample"):
            artifacts(rows + [record("v2", product)], target, {"v1": "test@1", "v2": "test@2"}, "local")

    def test_input_sections(self):
        text = """VMA LMA Size Align Out In Symbol
2 2 2 1 .text
2 2 a 1 /repo example/libcore.rlib(core.o):(.text)
c c 0 1 /repo example/libcore.rlib(core.o):(.data)
c c 3 1 <internal>:(.text)
f f b 1 /usr/lib/libc.a(std.o):(.text)
1a 1a a 1 /usr/lib/libc.a(other.o):(.rodata)
"""
        self.assertEqual(sections(text), {Path("/repo example/libcore.rlib"): 1,
                                           Path("/usr/lib/libc.a"): 2})
        for malformed in ("1a 1a a 1 relative.a(other.o):(.text)", "foo:(.text)"):
            with self.subTest(malformed=malformed), self.assertRaises(ValueError):
                sections(text + malformed)

    def test_incomplete(self):
        for text in ("VMA LMA Size Align Out In Symbol", "another linker"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                sections(text)
