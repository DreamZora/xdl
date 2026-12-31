"""Compare actual project builds to the editor over stdio, including unopened sources."""
from pathlib import Path
import shutil

from xumi_tools.project import ProjectError, build
from ..editor.test_server import COMPILER, LspClient, span

PIPE = Path(__file__).resolve().parents[1] / "logical_project/workspace"
PIN = '"basic.ops" = "../normal/ops.xum"'


class Packages(LspClient):
    def send(self, method, params=None, **extra):
        if method == "initialize":
            params = {"capabilities": {"workspace": {"workspaceEdit": {"documentChanges": True}},
                                       "textDocument": {"rename": {"prepareSupport": True}}}}
        super().send(method, params, **extra)

    def setUp(self):
        super().setUp()
        shutil.copytree(PIPE, self.root, dirs_exist_ok=True)
        self.manifest = self.root / "xumi.toml"
        self.lock = self.root / "xumi.lock"
        self.lock.unlink()
        self.top = self.root / "PipeAdd.xum"
        self.leaf = self.root / "lib/Leaf.xum"
        self.index = self.root / "srcroot/basic/ops.xum"
        self.add = self.index.with_name("Add.xum")
        shutil.copytree(self.root / "normal", self.index.parent)
        for package in ("high", "low"):
            self.scope(package, "srcroot")

    def scope(self, package, *roots, pin=False):
        relative = f"{package}/xumi.toml"
        text = (PIPE / relative).read_text()
        self.assertIn(PIN, text)
        binding = '"basic.ops" = "../srcroot/basic/ops.xum"' if pin else ""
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
        notices = self.refresh()
        for notice in notices.values():
            self.assertEqual(notice["diagnostics"], [])
        return notices

    def definition(self):
        where = self.request("textDocument/definition", textDocument=dict(uri=self.leaf.as_uri()),
                             position=dict(line=3, character=21))
        self.assertEqual(where, dict(uri=self.add.as_uri(), range=span(0, 7, 10)))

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
        self.assertEqual(via_roots.report["libraries"]["basic.ops"], "srcroot/basic/ops.xum")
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
        self.assertIn("low/xumi.toml", issue["message"])
        self.shutdown()

    def test_same_key_different_origins_even_with_identical_bytes(self):
        shutil.copytree(self.index.parent, self.root / "other/basic")
        self.scope("low", "other")
        # The diagnostic covers the source spelling, including spaces around the dot.
        self.leaf.write_text(self.leaf.read_text().replace("basic.ops", "basic . ops"))
        self.build_rejected("E_LIBRARY")
        self.begin()
        issue, = self.refresh()[self.leaf.as_uri()]["diagnostics"]
        self.assertEqual((issue["code"], issue["range"]), ("E_LIBRARY", span(0, 7, 18)))
        self.assertIn("basic.ops", issue["message"])
        self.shutdown()

    def test_only_directories_at_all_levels(self):
        # Remove every exact binding, including the root project's own library.
        shutil.copytree(self.root / "lib", self.root / "srcroot/common")
        for package in ("low", "high"):
            path = self.root / package / "xumi.toml"
            path.write_text(path.read_text().partition("[libraries]")[0])
        text = self.manifest.read_text()
        self.manifest.write_text('library_roots = ["srcroot"]\n' +
                                 text.partition("[libraries]")[0] + "[dependencies]" +
                                 text.partition("[dependencies]")[2])
        self.leaf = self.root / "srcroot/common/Leaf.xum"
        result = build(self.manifest, COMPILER, write_lock=True)
        self.assertEqual(result.report["libraries"], {
            "common.pack": "srcroot/common/pack.xum",
            "common.math": "srcroot/common/math.xum",
            "basic.ops": "srcroot/basic/ops.xum",
        })
        self.begin()
        self.clean()
        self.open(self.leaf.as_uri(), self.leaf.read_text())
        self.clean()
        self.definition()
        self.shutdown()

    def test_explicit_pin_shadows_only_local_candidates(self):
        shadow = self.root / "other/basic/ops.xum"
        shadow.parent.mkdir(parents=True)
        shadow.write_text("broken")
        self.scope("low", "other", "srcroot", pin=True)
        result = build(self.manifest, COMPILER, write_lock=True)
        self.assertEqual(result.report["libraries"]["basic.ops"], "srcroot/basic/ops.xum")
        self.begin()
        self.clean()
        self.open(self.leaf.as_uri(), self.leaf.read_text())
        self.clean()
        self.definition()
        self.shutdown()

    def test_memory_only_candidate_conflicts_in_unpinned_scope(self):
        # high pins the same index that low resolves by directory. The pin must
        # not hide low's ambiguity, even when both packages share Leaf.xum.
        self.scope("high", pin=True)
        self.scope("low", "srcroot", "other")
        candidate = self.root / "other/basic/ops.xum"
        candidate.parent.mkdir(parents=True)
        candidate.write_text(self.index.read_text())
        self.build_rejected("E_LIBRARY")
        candidate.unlink()
        build(self.manifest, COMPILER, write_lock=True)
        lock = self.lock.read_bytes()
        self.begin()
        self.clean()
        self.open(candidate.as_uri(), self.index.read_text())
        issue, = self.refresh()[self.leaf.as_uri()]["diagnostics"]
        self.assertEqual((issue["code"], issue["range"]), ("E_LIBRARY", span(0, 7, 16)))
        self.close(candidate.as_uri())
        cleared = self.clean()
        self.assertIn(self.leaf.as_uri(), cleared)
        self.assertIn(candidate.as_uri(), cleared)
        self.shutdown()
        self.assertFalse(candidate.exists())
        self.assertEqual(self.lock.read_bytes(), lock)

    def test_unsaved_leaf_diagnostic_and_repair(self):
        build(self.manifest, COMPILER, write_lock=True)
        source = self.add.read_text()
        self.begin()
        self.clean()
        self.open(self.add.as_uri(), source.replace("+& b", "+& missing"))
        notice = self.refresh()[self.add.as_uri()]
        self.assertEqual(notice["version"], 1)
        issue, = notice["diagnostics"]
        self.assertEqual((issue["code"], issue["range"], issue["data"]["instance"]),
                         ("E_NAME", span(1, 22, 29), "PipeAdd.narrow.op.add.cell"))
        related, = issue["relatedInformation"]
        self.assertEqual(related["location"], dict(uri=self.leaf.as_uri(), range=span(3, 9, 13)))
        self.change(self.add.as_uri(), 2, dict(range=span(1, 22, 29), text="b"))
        self.assertEqual(self.clean()[self.add.as_uri()]["version"], 2)
        self.shutdown()
        self.assertEqual(self.add.read_text(), source)

    def test_pinned_leaf_edit_blocks_rename_until_restored(self):
        build(self.manifest, COMPILER, write_lock=True)
        original = self.lock.read_bytes()
        source = self.add.read_text()
        self.begin()
        self.clean()
        self.open(self.add.as_uri(), source.replace("+& b", "+& a"))
        self.clean()
        params = dict(textDocument=dict(uri=self.top.as_uri()), position=dict(line=0, character=23))
        self.send("textDocument/prepareRename", params, id=7)
        error = self.receive()["error"]
        self.assertEqual(error["code"], -32602)
        self.assertIn("E_LOCK", error["message"])
        self.change(self.add.as_uri(), 2, dict(text=source))
        self.clean()
        self.assertEqual(self.request("textDocument/prepareRename", **params)["placeholder"], "Pack")
        preview = self.request("textDocument/rename", **params, newName="Combined")
        edit, = preview["documentChanges"]
        self.assertEqual(edit["textDocument"], dict(uri=self.top.as_uri(), version=1))
        self.assertEqual([e["newText"] for e in edit["edits"]], ["Combined", "Combined"])
        self.shutdown()
        self.assertEqual((self.lock.read_bytes(), self.add.read_text()), (original, source))
