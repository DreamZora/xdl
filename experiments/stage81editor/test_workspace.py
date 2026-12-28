"""F51: diagnose the same transitive user library as the compiler."""
import subprocess

from ..editor.test_server import COMPILER, LspClient, span
from . import CELL, INDEX, INNER, LEAF, MANIFEST, OTHER, PIN, ROOTS, TOP, prepare


class Roots(LspClient):
    def setUp(self):
        super().setUp()
        prepare(self.root)
        self.manifest = self.root / "xdl.toml"
        self.top = (self.root / "Top.xdl").as_uri()
        self.leaf = (self.root / LEAF).as_uri()
        self.inner = (self.root / INNER).as_uri()
        self.other = (self.root / OTHER).as_uri()

    def test_transitive_overlay_and_conflict(self):
        subprocess.run([COMPILER, "Top.xdl", "--library-root", ROOTS[0], "--library-root", ROOTS[1],
                        "--emit", "sv"], cwd=self.root, capture_output=True, check=True, timeout=10)
        self.start("--project", self.manifest)
        self.open(self.top, TOP)
        self.assertEqual(self.diagnostics(self.top, 1), [])
        self.open(self.leaf, CELL.replace("d ^ m", "d ^ missing"))
        self.assertEqual(self.diagnostics(self.top, 1), [])
        issue, = self.diagnostics(self.leaf, 1)
        self.assertEqual((issue["code"], issue["range"], issue["data"]["instance"]),
                         ("E_NAME", span(1, 18, 25), "Top.stage.unit"))
        self.change(self.leaf, 2, dict(range=span(1, 18, 25), text="m"))
        self.assertEqual(self.diagnostics(self.top, 1), [])
        self.assertEqual(self.diagnostics(self.leaf, 2), [])
        self.open(self.other, INDEX)
        self.assertEqual(self.diagnostics(self.top, 1), [])
        self.assertEqual(self.diagnostics(self.other, 1), [])
        conflict, = self.diagnostics(self.inner)
        self.assertEqual((conflict["code"], conflict["range"]), ("E_LIBRARY", span(0, 7, 15)))
        self.assertEqual(self.diagnostics(self.leaf, 2), [])
        self.close(self.other)
        self.assertEqual(self.diagnostics(self.other), [])
        self.assertEqual(self.diagnostics(self.top, 1), [])
        self.assertEqual(self.diagnostics(self.inner), [])
        self.assertEqual(self.diagnostics(self.leaf, 2), [])
        self.shutdown()
        self.assertEqual((self.root / LEAF).read_text(), CELL)
        self.assertFalse((self.root / OTHER).exists())

    def test_exact_key_wins(self):
        (self.root / OTHER).write_text("malformed")
        self.manifest.write_text(MANIFEST + PIN)
        self.start("--project", self.manifest)
        self.open(self.top, TOP)
        self.assertEqual(self.diagnostics(self.top, 1), [])
        self.open(self.inner, (self.root / INNER).read_text())
        self.assertEqual(self.diagnostics(self.top, 1), [])
        self.assertEqual(self.diagnostics(self.inner, 1), [])
        where = self.request("textDocument/definition", textDocument=dict(uri=self.inner),
                             position=dict(line=2, character=19))
        self.assertEqual(where, dict(uri=self.leaf, range=span(0, 7, 10)))
        self.shutdown()
