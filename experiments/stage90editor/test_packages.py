"""Compare actual project builds to the editor over stdio, including unopened sources."""
from pathlib import Path
import shutil

from xdl_tools.project import ProjectError, build
from ..editor.test_server import COMPILER, LspClient, span

PIPE = Path(__file__).resolve().parents[1] / "logical_project/workspace"
PIN = '"basic.ops" = "../normal/ops.xdl"'


class Packages(LspClient):
    def setUp(self):
        super().setUp()
        shutil.copytree(PIPE, self.root, dirs_exist_ok=True)
        self.manifest = self.root / "xdl.toml"
        self.lock = self.root / "xdl.lock"
        self.lock.unlink()
        self.top = self.root / "PipeAdd.xdl"
        self.leaf = self.root / "lib/Leaf.xdl"
        self.index = self.root / "srcroot/basic/ops.xdl"
        self.add = self.index.with_name("Add.xdl")
        shutil.copytree(self.root / "normal", self.index.parent)
        for package in ("high", "low"):
            self.scope(package, "srcroot")

    def scope(self, package, *roots, pin=False):
        relative = f"{package}/xdl.toml"
        text = (PIPE / relative).read_text()
        self.assertIn(PIN, text)
        binding = '"basic.ops" = "../srcroot/basic/ops.xdl"' if pin else ""
        dirs = ", ".join(f'"../{name}"' for name in roots)
        (self.root / relative).write_text(f"library_roots = [{dirs}]\n" + text.replace(PIN, binding))

    def begin(self):
        self.start("--project", self.manifest)
        self.open(self.top.as_uri(), self.top.read_text())

    def refresh(self):
        # A symbol request fences all notifications for the preceding edit.
        # In particular, a clear top-level diagnostic can hide an error in a private file.
        self.send("textDocument/documentSymbol", dict(textDocument=dict(uri=self.top.as_uri())), id=42)
        notices = {}
        while True:
            reply = self.receive()
            if "id" in reply:
                self.assertEqual(reply["id"], 42)
                self.assertIn("result", reply)
                self.assertIn(self.top.as_uri(), notices)
                return notices
            self.assertEqual(reply["method"], "textDocument/publishDiagnostics")
            params = reply["params"]
            self.assertNotIn(params["uri"], notices)
            notices[params["uri"]] = params

    def clean(self):
        for notice in self.refresh().values():
            self.assertEqual(notice["diagnostics"], [])

    def build_rejected(self, code):
        with self.assertRaises(ProjectError) as caught:
            build(self.manifest, COMPILER, write_lock=True)
        self.assertEqual(caught.exception.code, code)
        self.assertIn("basic.ops", str(caught.exception))
        self.assertFalse(self.lock.exists())

    def test_shared_index_via_independent_roots(self):
        for package in ("low", "high"):
            self.scope(package, pin=True)
        pinned = build(self.manifest, COMPILER, write_lock=True)
        for package in ("low", "high"):
            self.scope(package, "srcroot")
        via_roots = build(self.manifest, COMPILER, write_lock=True)
        self.assertEqual(via_roots.report["libraries"]["basic.ops"], "srcroot/basic/ops.xdl")
        for kind in ("sv", "v"):
            self.assertEqual(pinned.artifacts[kind], via_roots.artifacts[kind])
        self.begin()
        self.clean()
        self.shutdown()

    def test_low_cannot_borrow_high_root(self):
        self.scope("low")
        self.build_rejected("E_IMPORT")
        self.begin()
        issue, = self.refresh()[self.leaf.as_uri()]["diagnostics"]
        self.assertEqual((issue["code"], issue["range"]), ("E_IMPORT", span(0, 7, 16)))
        self.assertIn("low/xdl.toml", issue["message"])
        self.shutdown()

    def test_same_key_different_origins_even_with_identical_bytes(self):
        shutil.copytree(self.index.parent, self.root / "other/basic")
        self.scope("low", "other")
        self.build_rejected("E_LIBRARY")
        self.begin()
        issue, = [d for p in self.refresh().values() for d in p["diagnostics"]]
        self.assertEqual(issue["code"], "E_LIBRARY")
        self.assertIn("basic.ops", issue["message"])
        self.shutdown()
