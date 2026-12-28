"""Replay each held-out edit through the real stdio LSP. No project files are saved."""

from hashlib import sha256
import json
from pathlib import Path
import shutil

from ..editor.test_server import LspClient, span
from ..stage90editor.test_packages import Packages
from . import EVEN, MANIFEST, TIE, cases, edit

TOP = "SerialPort.xdl"
ENCODE = "tx/format/Encode.xdl"
EXTRA = "tx/extra/symbols/parity.xdl"


class Replay(LspClient):
    def receive(self):
        reply = super().receive()
        row = json.dumps(reply, ensure_ascii=False, sort_keys=True)
        self.log.append(row.replace(self.root.as_uri(), "file://<root>").replace(str(self.root), "<root>"))
        return reply

    def poll(self):
        # Fence each edit with a documentSymbol request and collect every publication,
        # including diagnostics on documents the client never opened.
        notices = Packages.refresh(self)
        self.assertLessEqual(self.versions.keys(), notices.keys())
        self.assertLessEqual(self.previous, notices.keys())
        issues = []
        for uri, notice in notices.items():
            self.assertEqual(notice.get("version"), self.versions.get(uri))
            for item in notice["diagnostics"]:
                self.assertEqual((item["source"], item["severity"]), ("xdl", 1))
                issues.append((uri, item))
        self.previous = {uri for uri, _ in issues}
        return issues

    def put(self, name, text):
        uri = (self.root / name).as_uri()
        if uri in self.versions:
            self.versions[uri] += 1
            self.change(uri, self.versions[uri], dict(text=text))
        else:
            self.versions[uri] = 1
            self.open(uri, text)
        return self.poll()

    def unsupported(self, name, text):
        self.open((self.root / name).as_uri(), text)
        self.assertEqual(self.receive(), dict(
            jsonrpc="2.0", method="window/logMessage",
            params=dict(type=1, message="expected XDL source, timing or a declared project image")))

    def name_error(self, issues, name):
        (uri, item), = issues
        self.assertEqual((uri, item["code"]), ((self.root / name).as_uri(), "E_NAME"))
        if name == TIE:
            where, instance = span(1, 26, 33), "SerialPort.pick.winner.rule"
            caller, at = "arb/policy/Arbitrate.xdl", span(1, 9, 13)
        else:
            where, instance = span(3, 21, 31), "SerialPort.sender.packet.parity"
            caller, at = ENCODE, span(3, 9, 15)
        self.assertEqual((item["range"], item["data"]["instance"]), (where, instance))
        related, = item["relatedInformation"]
        self.assertEqual(related["location"], dict(uri=(self.root / caller).as_uri(), range=at))

    def source_case(self, case, changes):
        originals = {name: (self.root / name).read_text()
                     for name in dict.fromkeys([TOP, *changes]) if name.endswith(".xdl")}
        for name, text in originals.items():
            self.assertEqual(self.put(name, text), [])
        sources = [name for name in changes if name in originals]
        for undo in (False, True):
            for name in sources:
                issues = self.put(name, (originals if undo else changes)[name])
                if case in ("missing", "both") and not undo:
                    self.name_error(issues, TIE)
                elif case == "both" and name == TIE:
                    self.name_error(issues, EVEN)
                elif name != sources[-1]:
                    # During the six-file edit the caller and callee ports differ.
                    (uri, item), = issues
                    self.assertEqual(item["code"], "E_PORT")
                    if name == TOP and not undo:
                        self.assertEqual((uri, item["range"]), (self.top.as_uri(), span(7, 72, 79)))
                else:
                    self.assertEqual(issues, [])
            if not undo and "smoke.jsonl" in changes:
                self.unsupported("smoke.jsonl", changes["smoke.jsonl"])
        for uri in reversed(list(self.versions)):
            self.close(uri)
            del self.versions[uri]
            if self.versions:
                self.assertEqual(self.poll(), [])
            else:
                self.assertEqual(self.diagnostics(uri), [])

    def root_error(self, issues, code):
        (uri, item), = issues
        self.assertEqual((uri, item["code"], item["range"]),
                         ((self.root / ENCODE).as_uri(), code, span(0, 7, 21)))
        self.assertIn(MANIFEST, item["message"])
        self.assertIn("symbols.parity", item["message"])

    def root_case(self, case, changes):
        issues = self.put(TOP, self.top.read_text())
        if case == "overlay_candidate":
            self.assertEqual(issues, [])
            self.root_error(self.put(EXTRA, changes[EXTRA]), "E_LIBRARY")
            uri = (self.root / EXTRA).as_uri()
            self.close(uri)
            del self.versions[uri]
            self.assertEqual(self.poll(), [])
            return
        code = "E_IMPORT" if case == "no_root" else "E_LIBRARY"
        self.root_error(issues, code)
        self.unsupported(MANIFEST, changes[MANIFEST])
        # A manifest is fixed at startup. Repair the import in the unsaved source,
        # reintroduce the faulty binding, then check recovery a second time.
        source = (self.root / ENCODE).read_text()
        probe = edit(source, "import symbols.parity as Check",
                     'import Check from "../lib/symbols/parity.xdl"')
        # Preserve the first failed recovery probe. An explicit path needs
        # the declared library name, not its original logical import alias.
        (uri, item), = self.put(ENCODE, probe)
        self.assertEqual((uri, item["code"]), ((self.root / ENCODE).as_uri(), "E_IMPORT"))
        self.assertIn("expected library Check, found Checks", item["message"])
        fixed = edit(edit(probe, "Check from", "Checks from"), "Check.Even", "Checks.Even")
        self.assertEqual(self.put(ENCODE, fixed), [])
        self.root_error(self.put(ENCODE, source), code)
        self.assertEqual(self.put(ENCODE, fixed), [])


def files(root):
    return {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}


def replay(compiler, project, mode, scenarios, *, roots=False):
    client = Replay()
    client.setUp()
    try:
        shutil.copytree(project, client.root, dirs_exist_ok=True)
        if roots:
            (case, changes), = scenarios.items()
            for name, text in changes.items():
                path = client.root / name
                path.parent.mkdir(exist_ok=True, parents=True)
                if case != "overlay_candidate" or name != EXTRA:
                    path.write_text(text)
        before = files(client.root)
        client.top = client.root / TOP
        client.log, client.versions, client.previous = [], {}, set()
        client.start("--compiler-session", mode, "--project", client.root / "xdl.toml",
                     compiler=compiler)
        replies = {}
        for case, changes in scenarios.items():
            client.log.clear()
            if roots:
                client.root_case(case, changes)
            else:
                client.source_case(case, changes)
            replies[case] = list(client.log)
        client.shutdown()
        client.assertEqual(files(client.root), before)
        return replies
    finally:
        client.doCleanups()


def check(compiler: Path, project: Path, mode: str) -> dict:
    scenarios = cases(project, False) | cases(project, True)
    roots = {key: scenarios.pop(key) for key in ("no_root", "ambiguous")}
    roots["overlay_candidate"] = roots["ambiguous"]
    warm = replay(compiler, project, mode, scenarios)
    result = {}
    for case, edits in (scenarios | roots).items():
        if case in roots:
            warm.update(replay(compiler, project, mode, {case: edits}, roots=True))
        cold = replay(compiler, project, "process", {case: edits}, roots=case in roots)
        if warm[case] != cold[case]:
            raise ValueError(f"{mode}/{case}: different LSP replies from fresh process")
        rows = warm[case]
        result[case] = dict(replies=len(rows), sha256=sha256("\n".join(rows).encode()).hexdigest())
    return result
