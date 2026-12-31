import shutil

from .test_navigation import Session
from xumi_tools.editor.text import Document, apply_changes, path_of
from xumi_tools.editor.server import Server
from xumi_tools.editor.rename import rename
from xumi_tools.project import build
from experiments.editor import COMPILER
from experiments.logical_project.__main__ import VECTORS
from experiments.stage45fmt.__main__ import snapshot
from experiments.stage45fmt.test_range import selection


class Rename(Session):
    transactional = True
    versioned = True

    def send(self, method, params=None, **extra):
        if method == "initialize":
            edit = {"documentChanges": self.versioned}
            if self.transactional:
                edit["failureHandling"] = "textOnlyTransactional"
            params = {"capabilities": {"workspace": {"workspaceEdit": edit},
                                       "textDocument": {"rename": {"prepareSupport": True}}}}
        super().send(method, params, **extra)

    def start_top(self):
        self.start("--project", self.manifest)
        self.open(self.top.as_uri(), self.source)
        self.clean((self.top, 1))
        self.use = self.at(self.top, 5, 4)
        self.alias = self.at(self.top, 4, 10)

    def open_members(self):
        self.open(self.leaf.as_uri(), self.body)
        self.clean((self.top, 1), (self.leaf, 1))
        self.open(self.index.as_uri(), self.index.read_text())
        self.clean((self.top, 1), (self.leaf, 1), (self.index, 1))

    def failure(self, pos, message, name=None, code=-32602):
        method = "textDocument/prepareRename" if name is None else "textDocument/rename"
        self.send(method, pos if name is None else dict(pos, newName=name), id=13)
        packet = self.receive()
        self.assertEqual((packet["id"], packet.get("error", {}).get("code")), (13, code), packet)
        self.assertNotIn("result", packet)
        self.assertIn(message, packet["error"]["message"])

    def prepare(self, pos, word):
        result = self.request("textDocument/prepareRename", **pos)
        self.assertEqual(result["placeholder"], word)
        self.assertEqual(result["range"]["start"], pos["position"])

    def preview(self, pos, word, name, original):
        self.prepare(pos, word)
        result = self.request("textDocument/rename", **pos, newName=name)
        self.assertEqual(result.keys(), {"documentChanges"})
        changed = {}
        for part in result["documentChanges"]:
            path = path_of(part["textDocument"]["uri"])
            version, text = original[path]
            self.assertNotIn(path, changed)
            self.assertEqual(part["textDocument"]["version"], version)
            edits = []
            for edit in part["edits"]:
                self.assertEqual(edit["newText"], name)
                edits.append({"range": edit["range"], "text": name})
            changed[path] = apply_changes(text, edits)
        return changed

    def disk(self):
        return {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

    def test_builtin_calls_do_not_belong_to_the_import_alias(self):
        source = ("import vendor.first as bits\n"
                  "module Top[W:pos=12](in floor_div:uint[$floor_div(W,12)],out q:bit){\n"
                  "const N=W/2\n"
                  "const K=$bits($ceil_div(N,4)-1)\n"
                  "fn ceil_div(x:uint[K])->bit{return bit_at(x,0)}\n"
                  "inst u=bits.Cell(d=ceil_div(floor_div))\n"
                  "drive q=u.q\n}")
        self.start("--project", self.manifest)
        uri = self.top.as_uri()
        self.open(uri, source)
        self.clean((self.top, 1))
        doc = dict(uri=uri)
        outline = self.request("textDocument/documentSymbol", textDocument=doc)
        self.assertEqual([s["name"] for s in outline],
                         ["bits", "Top", "W", "floor_div", "q", "N", "K", "ceil_div", "x", "u"])
        edit, = self.request("textDocument/rangeFormatting", textDocument=doc,
                             range=selection((3, 9), (3, 10)), options=dict(tabSize=2, insertSpaces=True))
        self.assertEqual(edit["newText"], "  const K = $bits($ceil_div(N, 4) - 1)")
        self.assertIsNone(self.request("textDocument/definition", **self.at(self.top, 3, 9)))
        alias = self.at(self.top, 5, 7)
        self.assertEqual(self.request("textDocument/definition", **alias), self.loc(self.top, 0, 23, 27))
        changed = self.preview(alias, "bits", "parts", {self.top: (1, source)})
        self.assertEqual(changed[self.top], source.replace("as bits", "as parts").replace("bits.", "parts."))
        self.change(uri, 2, dict(text=source.replace("W/2", "W/5")))
        issue, = self.diagnostics(uri, 2)
        self.assertEqual((issue["code"], issue["range"]), ("E_DIV", self.loc(self.top, 2, 9, 10)["range"]))
        self.change(uri, 3, dict(text=changed[self.top]))
        self.clean((self.top, 3))
        self.shutdown()

    def test_alias_then_cross_file_member_versions_and_format(self):
        before = self.disk()
        self.start_top()
        self.open_members()
        original = {self.top: (1, self.source)}
        alias = self.source.replace(" as A", " as Port").replace(" = A //", " = Port //")
        self.assertEqual(self.preview(self.alias, "A", "Port", original), {self.top: alias})
        self.change(self.top.as_uri(), 7, {"text": alias})
        self.clean((self.top, 7), (self.leaf, 1), (self.index, 1))
        base = {self.top: (7, alias), self.leaf: (1, self.body), self.index: (1, self.index.read_text())}
        expected = {self.top: alias.replace(". Cell(", ". Element("),
                    self.leaf: self.body.replace("module Cell", "module Element"),
                    self.index: self.index.read_text().replace("export Cell", "export Element")}
        self.assertEqual(self.preview(self.use, "Cell", "Element", base), expected)
        # No server mutation. A second request consumes no stale ticket.
        self.failure(self.use, "prepareRename", "Hidden", -32801)
        self.assertEqual(self.request("textDocument/definition", **self.use), self.loc(self.leaf, 0, 7, 11))
        versions = {self.top: 7, self.leaf: 1, self.index: 1}
        for path, text in expected.items():
            self.change(path.as_uri(), 8, {"text": text})
            versions[path] = 8
            # didChange notifications are individual and interim states may fail.
            for item in sorted(expected):
                issues = self.diagnostics(item.as_uri(), versions[item])
                if path == self.index:
                    self.assertEqual(issues, [])
        self.assertEqual(self.request("textDocument/definition", **self.use), self.loc(self.leaf, 0, 7, 14))
        self.shutdown()
        self.assertEqual(self.disk(), before)

    def test_conflicts_and_recovery(self):
        self.start_top()
        self.failure(self.use, "open all")
        self.open_members()
        for name, error in (("B", "shadow"), ("Cell", "shadow"), ("module", "E_"),
                            ("bad.blah", "identifier"), ("A", "identifier")):
            self.prepare(self.alias, "A")
            self.failure(self.alias, error, name)
        self.prepare(self.use, "Cell")
        self.failure(self.use, "shadow", "Top")
        self.prepare(self.use, "Cell")
        self.failure(self.alias, "selection", "Another", -32801)
        self.failure(self.at(self.top, 5, 11), "select")
        self.assertEqual(len(self.refs(self.use)), 3)
        self.assertEqual(len(self.preview(self.alias, "A", "Mine", {self.top: (1, self.source)})), 1)
        self.shutdown()

    def test_stale_version_close_reopen_and_disk_change(self):
        self.start_top()
        self.open_members()
        self.prepare(self.use, "Cell")
        self.change(self.leaf.as_uri(), 2, {"text": self.body})
        self.clean((self.top, 1), (self.leaf, 2), (self.index, 1))
        self.failure(self.use, "prepareRename", "Element", -32801)
        self.prepare(self.use, "Cell")
        self.close(self.leaf.as_uri())
        self.clean((self.leaf, None))
        self.clean((self.top, 1), (self.index, 1))
        self.open(self.leaf.as_uri(), self.body)
        self.clean((self.top, 1), (self.leaf, 1), (self.index, 1))
        self.failure(self.use, "prepareRename", "Element", -32801)
        self.prepare(self.use, "Cell")
        stale = dict(self.use, textDocument={"uri": self.top.as_uri(), "version": 0})
        self.failure(stale, "outdated", "Other", -32801)
        self.failure(stale, "outdated", code=-32801)
        self.prepare(self.use, "Cell")
        self.right.write_text(self.body+"// new comment")
        self.failure(self.use, "source", "Other", -32801)
        self.assertEqual(len(self.refs(self.use)), 3)
        self.shutdown()

    def test_lock_conflict_and_root_local_alias(self):
        build(self.manifest, COMPILER, write_lock=True)
        lock = self.manifest.with_suffix(".lock")
        initial = lock.read_bytes()
        self.start_top()
        self.open_members()
        self.failure(self.use, "E_LOCK")
        self.preview(self.alias, "A", "Local", {self.top: (1, self.source)})
        self.prepare(self.alias, "A")
        lock.write_text("{}")
        self.failure(self.alias, "source", "Local", -32801)
        self.failure(self.alias, "lock")
        lock.write_bytes(initial)
        self.change(self.leaf.as_uri(), 2, {"text": self.body+"// edit"})
        self.clean((self.top, 1), (self.leaf, 2), (self.index, 1))
        self.failure(self.alias, "E_LOCK")
        self.shutdown()
        self.assertEqual(lock.read_bytes(), initial)

    def test_unsupported_transaction_and_missing_versioned_edit_capability(self):
        self.transactional = False
        self.start_top()
        self.open_members()
        self.failure(self.use, "transactional")
        self.shutdown()

    def test_client_without_document_changes(self):
        self.versioned = False
        self.start_top()
        self.failure(self.alias, "documentChanges")
        self.shutdown()

    def test_replacement_text_limit_counts_every_use(self):
        server = Server(COMPILER, None, {"vendor.first": self.index, "other.first": self.left})
        server.versioned = True
        server.docs[self.top] = Document(self.top.as_uri(), 1, self.source)
        args = self.at(self.top, 4, 10)
        rename(server, "textDocument/prepareRename", self.top, args, 7)
        with self.assertRaisesRegex(ValueError, "limit"):
            rename(server, "textDocument/rename", self.top, dict(args, newName="Port"), 7)
        self.assertEqual(server.docs[self.top].text, self.source)

    def test_unused_member_may_still_reference_renamed_export(self):
        self.index.write_text('library Blocks { export Cell from "Cell.xum" private Spare from "Spare.xum" }')
        (self.root / "Spare.xum").write_text("module Spare(in x:bit){inst t = Cell(d=x)}")
        self.start_top()
        self.open_members()
        self.failure(self.use, "unchecked potential")
        self.shutdown()

    def test_packaged_project(self):
        folder = self.root / "move"
        shutil.copytree("experiments/logical_project/workspace", folder)
        shutil.copyfile(VECTORS, folder / "inputs.jsonl")
        baseline, _ = snapshot(COMPILER, folder, True)
        self.start("--project", folder/"xumi.toml")
        root = folder / "PipeAdd.xum"
        self.open(root.as_uri(), root.read_text())
        self.clean((root, 1))
        updated = self.preview(self.at(root, 0, 22), "Pack", "JoinLib", {root: (1, root.read_text())})
        self.assertEqual(updated[root], root.read_text().replace("Pack", "JoinLib"))
        self.failure(self.at(root, 14, 27), "E_LOCK")
        text = updated[root].replace("        inst joined", " inst  joined").replace(
            "hi = carry.hi)", "hi = carry.hi) // Pack.Join 😀")
        self.change(root.as_uri(), 2, {"text": text})
        self.clean((root, 2))
        options = dict(textDocument={"uri": root.as_uri()}, options=dict(insertSpaces=True, tabSize=4),
                       range=selection((14, 0), (15, 0)))
        edit, = self.request("textDocument/rangeFormatting", **options)
        changed = apply_changes(text, [dict(range=edit["range"], text=edit["newText"])])
        self.assertEqual(changed, updated[root].replace("hi = carry.hi)", "hi = carry.hi) // Pack.Join 😀"))
        self.change(root.as_uri(), 3, {"text": changed})
        self.clean((root, 3))
        self.assertEqual(self.request("textDocument/rangeFormatting", **options), [])
        second = changed.replace("right = rhs", "right = absentB")
        for version, broken, token in ((4, second.replace("left = lhs", "left = absentA"), "absentA"),
                                       (5, second, "absentB")):
            self.change(root.as_uri(), version, {"text": broken})
            failure, = self.diagnostics(root.as_uri(), version)
            self.assertEqual(failure["code"], "E_NAME")
            self.assertIn(token, failure["message"])
            self.failure(self.at(root, 0, 22), "E_NAME")
        self.change(root.as_uri(), 6, {"text": changed})
        self.clean((root, 6))
        self.assertEqual(self.request("textDocument/definition", **self.at(root, 14, 31)),
                         self.loc(folder/"lib/Join.xum", 0, 7, 11))
        self.shutdown()
        # Simulate accepting the complete client edit in a new empty workspace.
        moved = self.root / "replay"
        shutil.copytree(folder, moved)
        (moved / root.name).write_text(changed)
        build(moved / "xumi.toml", COMPILER, locked=True)
        final, _ = snapshot(COMPILER, moved, True)
        self.assertEqual(baseline, final)
        self.assertEqual(final["checked"], 6)

    def test_private_helper_multiple_calls_and_no_caller_edits(self):
        helper = self.root / "Internal.xum"
        helper.write_text('module H(in d:bit,out q:bit){drive q=!d}')
        self.index.write_text('library Blocks { export Cell from "Cell.xum" private H from "Internal.xum" }')
        self.body = 'module Cell(in d:bit,out q:bit){inst a=H(d=d) inst b=H(d=a.q) drive q=b.q}'
        self.leaf.write_text(self.body)
        self.start_top()
        self.open_members()
        self.open(helper.as_uri(), helper.read_text())
        self.clean((self.top, 1), (self.leaf, 1), (self.index, 1), (helper, 1))
        base = {p: (1, p.read_text()) for p in (self.index, self.leaf, helper)}
        expected = {p: text.replace("H", "Invert") for p, (_, text) in base.items()}
        self.assertEqual(self.preview(self.at(helper, 0, 7), "H", "Invert", base), expected)
        self.shutdown()

    def test_multiple_open_roots_and_implicit_key(self):
        self.start("--library", f"vendor.first={self.index}", "--library", f"other.first={self.left}")
        caller = self.root / "Caller.xum"
        text = ('import vendor.first\nmodule Caller(in x:bit,out q:bit){'
                'inst c=first.Cell(d=x) drive q=c.q}')
        self.open(self.top.as_uri(), self.source)
        self.clean((self.top, 1))
        self.open(caller.as_uri(), text)
        self.clean((caller, 1))
        self.failure(self.at(caller, 0, 14), "explicit")
        self.assertEqual(len(self.refs(self.at(self.top, 5, 4))), 4)
        self.open(self.leaf.as_uri(), self.body)
        self.clean((self.top, 1), (self.leaf, 1), (caller, 1))
        self.open(self.index.as_uri(), self.index.read_text())
        self.clean((self.top, 1), (self.leaf, 1), (caller, 1), (self.index, 1))
        base = {self.top: (1, self.source), caller: (1, text),
                self.leaf: (1, self.body), self.index: (1, self.index.read_text())}
        preview = self.preview(self.at(self.top, 5, 4), "Cell", "Entry", base)
        self.assertEqual(preview.keys(), base.keys())
        self.assertEqual(preview[caller], text.replace("first.Cell", "first.Entry"))
        self.shutdown()
