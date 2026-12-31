"""Synchronous stdio Language Server Protocol subset for local Xumi files."""

import json
from pathlib import Path
import subprocess
import sys

from .diagnostics import Workspace
from .impact import DIFF, PIN, hardware
from .navigation import navigate
from .rename import Stale, rename
from .session import CompilerSession
from .syntax import format_text, symbols
from .text import Document, apply_changes, end_position, offset, path_of, position, units

LIMIT = 16 * 1024 * 1024
CAPABILITIES = {
    "positionEncoding": "utf-16",
    "textDocumentSync": {"openClose": True, "change": 2},
    "documentFormattingProvider": True,
    "documentRangeFormattingProvider": True,
    "documentSymbolProvider": True,
    "definitionProvider": True,
    "referencesProvider": True,
    "experimental": {"xumiHardwareDiff": {"pin": PIN, "compare": DIFF}},
}
FORMATTING = {"textDocument/formatting", "textDocument/rangeFormatting"}
NAVIGATION = {"textDocument/definition", "textDocument/references"}
RENAME = {"textDocument/prepareRename", "textDocument/rename"}
REQUESTS = {"initialize", "shutdown", "textDocument/documentSymbol", PIN, DIFF,
            *FORMATTING, *NAVIGATION, *RENAME}
NOTICES = {"initialized", "textDocument/didOpen", "textDocument/didChange", "textDocument/didClose"}


def read_frame(stream):
    """An invalid length loses the frame boundary and must terminate the stream."""
    remaining = 8192
    length = None
    while True:
        line = stream.readline(remaining + 1)
        if not line and remaining == 8192:
            return None
        remaining -= len(line)
        if not line or remaining < 0:
            raise ValueError("truncated or oversized header")
        if line == b"\r\n":
            break
        name, sep, value = line.partition(b":")
        if not sep:
            raise ValueError("invalid header")
        if name.lower() == b"content-length":
            if length is not None or not value.strip().isdigit():
                raise ValueError("invalid Content-Length")
            length = int(value)
    if length is None or length > LIMIT:
        raise ValueError("missing or excessive Content-Length")
    payload = stream.read(length)
    if len(payload) != length:
        raise ValueError("truncated message")
    return payload


def send(**message):
    payload = json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=True).encode("utf-8")
    sys.stdout.buffer.write(f"Content-Length: {len(payload)}\r\n\r\n".encode() + payload)
    sys.stdout.buffer.flush()


def error(code, message, request_id=None):
    send(id=request_id, error={"code": code, "message": message})


def formatting(text, options, selection=None):
    """Expand a nonempty UTF-16 selection to touched lines without replacing their outer EOLs."""
    size, spaces = options["tabSize"], options["insertSpaces"]
    if type(size) is not int or not 1 <= size <= 16 or type(spaces) is not bool:
        raise ValueError("expected tabSize 1..16 and boolean insertSpaces")
    if selection is not None:
        start, end = selection["start"], selection["end"]
        a, b = offset(text, start), offset(text, end)
        if a > b:
            raise ValueError("reversed range")
        if a == b:
            return []
        first, last = start["line"], end["line"] - (end["character"] == 0)
    formatted = format_text(text, size * " " if spaces else "\t", max_chars=LIMIT)
    if selection is None:
        span = {"start": position(0, 0), "end": end_position(text)}
    else:
        # Compute the depth from the complete document, including preceding
        # delimiters, then return just the selected lines of the edit.
        lines = text.split("\n")[first:last+1]
        span = {"start": position(first, 0),
                "end": position(last, units(lines[-1].removesuffix("\r")))}
        text = "\n".join(lines).removesuffix("\r")
        formatted = "\n".join(formatted.split("\n")[first:last+1]).removesuffix("\r")
    return [] if formatted == text else [{"range": span, "newText": formatted}]


class Server:
    def __init__(self, compiler: Path, project=None, libraries=None, compiler_session="process"):
        self.compiler = compiler
        self.session = CompilerSession(compiler, compiler_session)
        self.project = project
        self.libraries = libraries or {}
        self.images = set(project.images.values()) if project else set()
        self.members = {project.source, *project.libs, *project.timing, *self.images} if project else set()
        self.docs: dict[Path, Document] = {}
        self.groups = {}
        self.issues = {}
        self.versioned = self.transactional = False
        self.prepared = None
        self.baseline = None
        self.initialized = self.shutdown = False

    def uri(self, path):
        return self.docs[path].uri if path in self.docs else path.as_uri()

    def publish(self, path, diagnostics, uri=None):
        params = {"uri": uri or self.uri(path), "diagnostics": diagnostics}
        if path in self.docs:
            params["version"] = self.docs[path].version
        send(method="textDocument/publishDiagnostics", params=params)

    def diagnostic(self, target, diagnostic, related):
        if related:
            source, span = related
            location = {"uri": self.uri(source), "range": span}
            diagnostic["relatedInformation"] = [{"location": location, "message": "Related source"}]
        return target, diagnostic

    def refresh(self, path):
        workspace = Workspace(self.project, self.docs, self.libraries)
        groups = workspace.groups()
        affected = set()
        for root in self.groups.keys() | groups.keys():
            old, new = self.groups.get(root, set()), groups.get(root, set())
            if old == new and path not in new:
                continue
            affected.update((old | new) & self.docs.keys())
            for target, _ in self.issues.pop(root, ()):
                if target != path:
                    affected.add(target)
            if not new:
                continue
            notices = []
            impact = {} if self.baseline and root == self.baseline.root else None
            issue = workspace.check(self.session, root, new, notices=notices, impact=impact)
            items = [self.diagnostic(*item) for item in ([issue] if issue else notices)]
            if items:
                self.issues[root] = items
                affected.update(p for p, _ in items)
            if impact is not None:
                self.baseline.live = impact, items
        self.groups = groups
        # Include teardown in the time to the first diagnostic. Other LSP
        # requests (e.g. rename) close their snapshot in handle().
        if self.session.mode == "snapshot":
            self.session.close()
        # More than one open caller can depend on the same library file.
        for source in sorted(affected):
            items = [item for _, issues in sorted(self.issues.items())
                     for target, item in issues if source == target]
            self.publish(source, items)

    def document(self, method, params):
        if method in NOTICES:
            # Also invalidate on close/reopen with the same version number
            # or a rejected didChange notification.
            self.prepared = None
        item = params["textDocument"]
        uri = item["uri"]
        path = path_of(uri, self.images)
        if method == "textDocument/didOpen":
            if path in self.docs or type(item["version"]) is not int:
                raise ValueError("already open or invalid version")
            if path.suffix == ".xumt" and path not in self.members:
                raise ValueError("opening timing requires --project")
            text = apply_changes("", [{"text": item["text"]}])
            self.docs[path] = Document(uri, item["version"], text)
            self.refresh(path)
            return
        doc = self.docs.get(path)
        if not doc or doc.uri != uri:
            raise ValueError("document is not open")
        if method == "textDocument/didClose":
            if self.baseline and path in self.baseline.members:
                self.baseline = None
            del self.docs[path]
            self.publish(path, [], uri)
            self.refresh(path)
        elif method == "textDocument/didChange":
            self.docs[path] = doc.changed(item["version"], params["contentChanges"])
            self.refresh(path)
        elif method in (PIN, DIFF):
            return hardware(self, method, path, params)
        elif method in RENAME:
            return rename(self, method, path, params, LIMIT)
        elif method in NAVIGATION:
            if path in self.images or path.suffix != ".xum":
                return None if method == "textDocument/definition" else []
            return navigate(self, method, path, params)
        elif path in self.images:
            # Image words are data, even if a filename happens to end in .xum.
            return []
        elif method == "textDocument/documentSymbol":
            return symbols(uri, doc.text)
        elif method in FORMATTING:
            if method == "textDocument/rangeFormatting":
                if not isinstance(params["range"], dict):
                    raise ValueError("expected a formatting range")
                return formatting(doc.text, params["options"], params["range"])
            return formatting(doc.text, params["options"])

    def handle(self, packet):
        if (not isinstance(packet, dict) or packet.get("jsonrpc") != "2.0"
                or not isinstance(packet.get("method"), str)
                or "id" in packet and type(packet["id"]) not in (int, str)):
            return error(-32600, "Invalid Request")
        method = packet["method"]
        if "id" not in packet and method == "exit":
            return 0 if self.shutdown else 1
        request = "id" in packet
        if not self.initialized and method != "initialize":
            if request:
                error(-32002, "Server not initialized", packet["id"])
            return
        if self.shutdown or (self.initialized and method == "initialize"):
            if request:
                error(-32600, "Invalid server state", packet["id"])
            return
        if request and method not in REQUESTS:
            return error(-32601, "Method not found", packet["id"])
        if not request and method not in NOTICES:
            return
        try:
            if method == "initialize":
                caps = (packet.get("params") or {}).get("capabilities", {})
                edit = caps.get("workspace", {}).get("workspaceEdit", {})
                self.versioned = edit.get("documentChanges") is True
                self.transactional = edit.get("failureHandling") in ("transactional", "textOnlyTransactional")
                prepare = caps.get("textDocument", {}).get("rename", {}).get("prepareSupport") is True
                self.initialized = True
                result = {"capabilities": dict(CAPABILITIES, renameProvider=(
                    {"prepareProvider": True} if self.versioned and prepare else False))}
            elif method == "shutdown":
                self.shutdown = True
                result = None
            elif method == "initialized":
                return
            else:
                try:
                    result = self.document(method, packet["params"])
                finally:
                    if self.session.mode == "snapshot":
                        self.session.close()
            if request:
                send(id=packet["id"], result=result)
        except Stale as exc:
            error(-32801, str(exc), packet["id"])
        except (KeyError, IndexError, AttributeError, ValueError, TypeError, OSError, RuntimeError,
                subprocess.SubprocessError) as exc:
            if request:
                error(-32602, str(exc), packet["id"])
            else:
                send(method="window/logMessage", params={"type": 1, "message": str(exc)})


def serve(compiler, project, libraries=None, compiler_session="process"):
    server = Server(compiler, project, libraries, compiler_session)
    try:
        return _loop(server)
    finally:
        server.session.close()


def _loop(server):
    while (payload := read_frame(sys.stdin.buffer)) is not None:
        try:
            packet = json.loads(payload.decode("utf-8"))
        except (ValueError, RecursionError):
            error(-32700, "Parse error")
            continue
        status = server.handle(packet)
        if status is not None:
            return status
    return 1
