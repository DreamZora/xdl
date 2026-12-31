"""Input inventory validation independent of Rust compilation."""

from hashlib import sha256
import json
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from xumi_tools.project import ProjectError, resolve
from xumi_tools.project.sources import has_import, source_graph


class SourceTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.top = self.root / "Top.xum"
        self.top.write_text('// blank\n  import // library name follows\n Blocks from "lib.xum"\nmodule Top() {}')
        (self.root / "lib.xum").write_text('library Blocks { export Gate from "Gate.xum" }')
        (self.root / "Gate.xum").write_text("module Gate() {}")
        self.rows = [dict(path=p, name=n, library=lib, public=True, kind=kind,
                          sha256=sha256((self.root / p).read_bytes()).hexdigest())
                     for p, n, lib, kind in [("Top.xum", "Top", None, "module"),
                                             ("lib.xum", "Blocks", "Blocks", "library"),
                                             ("Gate.xum", "Gate", "Blocks", "module")]]

    def graph(self):
        payload = json.dumps(dict(format="xumi-sources-v1", files=self.rows)).encode()
        with patch("subprocess.run", return_value=CompletedProcess([], 0, payload)):
            return source_graph("xumi", self.root, self.top.name, [])

    def test_header_gate(self):
        self.assertTrue(has_import(self.top))
        self.top.write_text('// import Blocks from "missing"\r\n\nmodule Top() {}')
        with patch("subprocess.run") as command:
            self.assertFalse(source_graph("xumi", self.root, self.top.name, []))
            command.assert_not_called()

    def test_duplicate_omission_and_stale_bytes(self):
        self.assertEqual(len(self.graph()), 3)
        first = self.rows.pop(0)
        with self.assertRaisesRegex(ProjectError, "missing explicit source"):
            self.graph()
        self.rows.extend([first, first])
        with self.assertRaisesRegex(ProjectError, "duplicate"):
            self.graph()
        self.rows.pop()
        self.top.write_text(self.top.read_text() + "\n")
        with self.assertRaisesRegex(ProjectError, "SHA-256"):
            self.graph()

    def test_static_manifest_does_not_claim_full_inventory(self):
        manifest = self.root / "xumi.toml"
        manifest.write_text('version=1\ntop="Top"\nsource="Top.xum"\n')
        project = resolve(manifest)
        self.assertEqual(project.source, self.top)
        self.assertEqual(project.libs, ())
        with self.assertRaisesRegex(ProjectError, "compiler"):
            project.lock()
