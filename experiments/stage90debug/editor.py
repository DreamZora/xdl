"""Drive one real editor and retain the live buffers consumed by the debugger."""
import sys

from xumi_tools.editor.text import apply_changes, path_of, units
from xumi_tools.project import digest
from ..editor.test_server import LspClient, span
from ..stage86projects import LEAF
from . import MEASURE, PACK, TOP, fixture

INDEX = "measure/lib/signal/level.xum"


class Editor(LspClient):
    def send(self, method, params=None, **extra):
        if method == "initialize":
            edit = dict(documentChanges=True, failureHandling="textOnlyTransactional")
            params = dict(capabilities=dict(workspace=dict(workspaceEdit=edit),
                                            textDocument=dict(rename=dict(prepareSupport=True))))
        super().send(method, params, **extra)

    def begin(self, compiler):
        fixture(self.root)
        self.live = {}
        self.versions = {}
        self.guards = []
        # Only the first invocation emits a truncated reply. Subsequent calls
        # exec the real compiler, including lock checks during a rename.
        wrapper = self.root / "compiler"
        wrapper.write_text(f"""#!{sys.executable}
import os, sys
from pathlib import Path
flag = Path(__file__).with_name('partial')
if flag.exists():
    flag.unlink()
    input()
    sys.stdout.write('{{"version":1,')
    sys.exit(1)
os.execv({str(compiler)!r}, sys.argv)
""")
        wrapper.chmod(0o700)
        (self.root / "partial").touch()
        self.start("--compiler-session", "persistent", "--project", self.root/"xumi.toml",
                   compiler=wrapper)
        self.update(TOP, fault=(TOP, "E_EDITOR_CHECK"))
        self.update(TOP)
        self.disk = self.files()

    def files(self):
        return {str(p.relative_to(self.root)): digest(p) for p in self.root.rglob("*") if p.is_file()}

    def source_uri(self, name):
        return (self.root / name).as_uri()

    def update(self, name, text=None, *, fault=None, extra=()):
        """Check every notification, including the one clearing an unopened file."""
        if text is None:
            text = (self.root / name).read_text()
        version = self.versions.get(name, 0) + 1
        self.versions[name] = version
        self.live[name] = text
        if version == 1:
            self.open(self.source_uri(name), text)
        else:
            self.change(self.source_uri(name), version, dict(text=text))
        found = None
        for path in sorted(set(self.live) | set(extra)):
            issues = self.diagnostics(self.source_uri(path), self.versions.get(path))
            if fault and path == fault[0]:
                found, = issues
                self.assertEqual((found["code"], found["severity"]), (fault[1], 1))
                self.guards.append(dict(file=path, code=found["code"], range=found["range"],
                                        version=self.versions.get(path)))
            else:
                self.assertEqual(issues, [])
        self.assertEqual(found is not None, bool(fault))
        return found

    def at(self, name, token):
        text = self.live[name]
        self.assertEqual(text.count(token), 1)
        prefix = text.split(token)[0]
        return dict(textDocument=dict(uri=self.source_uri(name)), position=dict(
            line=prefix.count("\n"), character=units(prefix.split("\n")[-1])))

    def refuse(self, method, args, reason, code=-32602):
        self.send("textDocument/" + method, args, id=7)
        reply = self.receive()
        self.assertEqual((reply["id"], reply["error"]["code"]), (7, code))
        self.assertNotIn("result", reply)
        self.assertIn(reason, reply["error"]["message"])
        self.guards.append(dict(method=method, code=reply["error"]["code"], reason=reason))

    def missing_source(self):
        self.update(MEASURE)
        location = self.at(MEASURE, "Threshold")
        leaf = self.root / LEAF
        data = leaf.read_bytes()
        leaf.unlink()
        issue = self.update(TOP, fault=(INDEX, "E_IO"), extra=[INDEX])
        self.assertEqual(issue["range"], span(1, 26, 41))
        self.assertEqual(issue["relatedInformation"][0]["location"],
                         dict(uri=leaf.as_uri(), range=span(0, 0, 0)))
        self.refuse("definition", location, "E_IO")
        leaf.write_bytes(data)
        self.update(TOP, extra=[INDEX])
        self.assertEqual(self.request("textDocument/definition", **location),
                         dict(uri=leaf.as_uri(), range=span(0, 7, 16)))
        self.refuse("prepareRename", location, "E_LOCK")
        self.update(LEAF)

    def refactor(self):
        self.update(PACK)
        pos = self.at(TOP, "Pack")
        self.assertEqual(self.request("textDocument/definition", **pos),
                         dict(uri=self.source_uri(PACK), range=span(0, 7, 11)))
        ticket = self.request("textDocument/prepareRename", **pos)
        self.assertEqual(ticket["placeholder"], "Pack")
        prefix = "// Pack 😀   keep this spacing\n"
        marked = prefix + self.live[PACK].replace("    drive word = ", " drive   word=")
        self.update(PACK, marked)
        self.refuse("rename", dict(pos, newName="Encode"), "prepareRename", -32801)
        options = dict(textDocument=dict(uri=self.source_uri(PACK)),
                       options=dict(tabSize=4, insertSpaces=True), range=span(2, 2, 9))
        formatting, = self.request("textDocument/rangeFormatting", **options)
        self.assertEqual(formatting["range"], span(2, 0, len(marked.splitlines()[2])))
        formatted = apply_changes(marked, [dict(text=formatting["newText"], range=formatting["range"])])
        self.assertEqual(formatted, prefix + (self.root / PACK).read_text())
        self.update(PACK, formatted)
        self.assertEqual(self.request("textDocument/rangeFormatting", **options), [])
        self.assertEqual(self.request("textDocument/prepareRename", **pos), ticket)
        reply = self.request("textDocument/rename", **pos, newName="Encode")
        original = {name: self.versions[name] for name in (TOP, PACK)}
        changes = {}
        for part in reply["documentChanges"]:
            doc = part["textDocument"]
            name = str(path_of(doc["uri"]).relative_to(self.root))
            self.assertNotIn(name, changes)
            self.assertEqual(doc["version"], original[name])
            edit, = part["edits"]
            self.assertEqual(edit["newText"], "Encode")
            changes[name] = apply_changes(self.live[name], [dict(text=edit["newText"], range=edit["range"])])
        self.assertEqual(changes, {name: self.live[name].replace("Pack(", "Encode(")
                                   for name in original})
        # didChange is per document even after a transactional client edit.
        self.update(TOP, changes[TOP], fault=(TOP, "E_MODULE"))
        self.update(PACK, changes[PACK])
        definition = self.request("textDocument/definition", **self.at(TOP, "Encode"))
        self.assertEqual(definition, dict(uri=self.source_uri(PACK), range=span(1, 7, 13)))
        return dict(versions=original, definition=definition["range"], formatted=formatting["range"])

    def break_leaf(self):
        bad = self.live[LEAF].replace(">= limit", ">= missing")
        issue = self.update(LEAF, bad, fault=(LEAF, "E_NAME"))
        self.assertEqual(issue["range"], span(1, 26, 33))
        self.assertEqual(issue["data"], dict(instance="Capture.filter.compare", params={}))
        self.assertEqual(issue["relatedInformation"][0]["location"],
                         dict(uri=self.source_uri(MEASURE), range=span(9, 13, 20)))
        self.refuse("definition", self.at(MEASURE, "Threshold"), "E_NAME")
        return issue

    def restore(self):
        self.update(LEAF)
        self.update(TOP, fault=(TOP, "E_MODULE"))
        self.update(PACK)
        self.assertEqual(self.request("textDocument/definition", **self.at(TOP, "Pack")),
                         dict(uri=self.source_uri(PACK), range=span(0, 7, 11)))
        self.shutdown()
        self.assertEqual(self.files(), self.disk)
