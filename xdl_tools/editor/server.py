"""Synchronous stdio Language Server Protocol subset for local XDL files."""

import json
from pathlib import Path
import sys

from .diagnostics import Workspace
from .syntax import format_text, symbols
from .text import Document, apply_changes, end_position, path_of, position

CAPABILITIES = {
    "positionEncoding": "utf-16",
    "textDocumentSync": {"openClose": True, "change": 2},
    "documentFormattingProvider": True,
    "documentSymbolProvider": True,
}
REQUESTS = {"initialize", "shutdown", "textDocument/formatting", "textDocument/documentSymbol"}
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
    if length is None or length > 16 * 1024 * 1024:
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


class Server:
    def __init__(self, compiler: Path, project=None, libraries=None):
        self.compiler = compiler
        self.project = project
        self.libraries = libraries or {}
        self.images = set(project.images.values()) if project else set()
        self.members = {project.source, *project.libs, *project.timing, *self.images} if project else set()
        self.docs: dict[Path, Document] = {}
        self.groups = {}
        self.issues = {}
        self.initialized = self.shutdown = False

    def uri(self, path):
        return self.docs[path].uri if path in self.docs else path.as_uri()

    def publish(self, path, diagnostics, uri=None):
        params = {"uri": uri or self.uri(path), "diagnostics": diagnostics}
        if path in self.docs:
            params["version"] = self.docs[path].version
        send(method="textDocument/publishDiagnostics", params=params)

    def refresh(self, path):
        workspace = Workspace(self.project, self.docs, self.libraries)
        groups = workspace.groups()
        affected = set()
        for root in self.groups.keys() | groups.keys():
            old, new = self.groups.get(root, set()), groups.get(root, set())
            if old == new and path not in new:
                continue
            affected.update((old | new) & self.docs.keys())
            previous = self.issues.pop(root, None)
            if previous and previous[0] != path:
                affected.add(previous[0])
            if not new:
                continue
            issue = workspace.check(self.compiler, root, new)
            if issue:
                target, diagnostic, related = issue
                if related:
                    source, span = related
                    location = {"uri": self.uri(source), "range": span}
                    diagnostic["relatedInformation"] = [{"location": location, "message": "Related source"}]
                self.issues[root] = target, diagnostic
                affected.add(target)
        self.groups = groups
        # More than one open caller can depend on the same library file.
        for source in sorted(affected):
            items = [item for _, (target, item) in sorted(self.issues.items()) if source == target]
            self.publish(source, items)

    def document(self, method, params):
        item = params["textDocument"]
        uri = item["uri"]
        path = path_of(uri, self.images)
        if method == "textDocument/didOpen":
            if path in self.docs or type(item["version"]) is not int:
                raise ValueError("already open or invalid version")
            if path.suffix == ".xdlt" and path not in self.members:
                raise ValueError("opening timing requires --project")
            text = apply_changes("", [{"text": item["text"]}])
            self.docs[path] = Document(uri, item["version"], text)
            self.refresh(path)
            return
        doc = self.docs.get(path)
        if not doc or doc.uri != uri:
            raise ValueError("document is not open")
        if method == "textDocument/didClose":
            del self.docs[path]
            self.publish(path, [], uri)
            self.refresh(path)
        elif method == "textDocument/didChange":
            self.docs[path] = doc.changed(item["version"], params["contentChanges"])
            self.refresh(path)
        elif path in self.images:
            # Image words are data, even if a filename happens to end in .xdl.
            return []
        elif method == "textDocument/documentSymbol":
            return symbols(uri, doc.text)
        elif method == "textDocument/formatting":
            opts = params["options"]
            size, spaces = opts["tabSize"], opts["insertSpaces"]
            if type(size) is not int or not 1 <= size <= 16 or type(spaces) is not bool:
                raise ValueError("expected tabSize 1..16 and boolean insertSpaces")
            text = format_text(doc.text, size * " " if spaces else "\t")
            span = {"start": position(0, 0), "end": end_position(doc.text)}
            return [] if text == doc.text else [{"range": span, "newText": text}]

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
                self.initialized = True
                result = {"capabilities": CAPABILITIES}
            elif method == "shutdown":
                self.shutdown = True
                result = None
            elif method == "initialized":
                return
            else:
                result = self.document(method, packet["params"])
            if request:
                send(id=packet["id"], result=result)
        except (KeyError, ValueError, TypeError, OSError, RuntimeError) as exc:
            if request:
                error(-32602, str(exc), packet["id"])
            else:
                send(method="window/logMessage", params={"type": 1, "message": str(exc)})


def serve(compiler, project, libraries=None):
    server = Server(compiler, project, libraries)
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
