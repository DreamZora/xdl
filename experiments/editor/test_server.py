"""An actual stdio client. Wait for each reply before sending the next request."""

import json
from pathlib import Path
from queue import Queue
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from . import COMPILER, EDITOR


def span(line, start, end):
    return {"start": {"line": line, "character": start},
            "end": {"line": line, "character": end}}


class LspClient(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(prefix="编辑 # % ")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.uri = (self.root / "文档.xum").as_uri()

    def start(self, *args, compiler=COMPILER):
        self.proc = subprocess.Popen([*EDITOR, "lsp", "--compiler", compiler, *args],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE)
        self.addCleanup(self.stop)
        self.replies = Queue()

        def read():
            while header := self.proc.stdout.readline():
                count = int(header.split(b": ")[1])
                if self.proc.stdout.readline() != b"\r\n":
                    break
                self.replies.put(json.loads(self.proc.stdout.read(count)))
        self.reader = Thread(target=read, daemon=True)
        self.reader.start()
        self.send("initialize", {"capabilities": {}}, id="init")
        result = self.receive()
        self.assertEqual(result["id"], "init")
        flags = result["result"]["capabilities"]
        self.assertEqual((flags["positionEncoding"], flags["textDocumentSync"]["change"]),
                         ("utf-16", 2))
        self.send("initialized")

    def stop(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait(timeout=5)
        self.reader.join(timeout=5)
        for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            stream.close()

    def shutdown(self):
        self.assertIsNone(self.request("shutdown"))
        self.send("exit")
        self.assertEqual(self.proc.wait(timeout=5), 0)
        self.assertEqual(self.proc.stderr.read(), b"")

    def receive(self):
        packet = self.replies.get(timeout=10)
        self.assertEqual(packet["jsonrpc"], "2.0")
        return packet

    def send(self, method, params=None, **extra):
        raw = json.dumps(dict(jsonrpc="2.0", method=method, params=params, **extra),
                         ensure_ascii=False).encode()
        self.raw(raw)

    def raw(self, raw):
        header = f"Content-Type: application/vscode-jsonrpc; charset=utf-8\r\ncontent-length: {len(raw)}\r\n\r\n"
        self.proc.stdin.write(header.encode() + raw)
        self.proc.stdin.flush()

    def request(self, method, **params):
        self.send(method, params, id=41)
        packet = self.receive()
        self.assertEqual(packet["id"], 41)
        return packet["result"]

    def open(self, uri, source):
        self.send("textDocument/didOpen",
                  {"textDocument": {"uri": uri, "languageId": "xumi", "version": 1, "text": source}})

    def change(self, uri, version, *changes):
        self.send("textDocument/didChange",
                  {"textDocument": {"uri": uri, "version": version}, "contentChanges": changes})

    def close(self, uri):
        self.send("textDocument/didClose", {"textDocument": {"uri": uri}})

    def diagnostics(self, uri, version=None):
        notice = self.receive()
        self.assertEqual(notice["method"], "textDocument/publishDiagnostics")
        params = notice["params"]
        self.assertEqual((params["uri"], params.get("version")), (uri, version))
        return params["diagnostics"]

    def rejected(self):
        self.assertEqual(self.receive()["method"], "window/logMessage")


class Client(LspClient):
    def test_unsaved_utf16_and_versioned_changes(self):
        self.start()
        uri = self.uri
        doc = {"uri": uri}
        self.open(uri, "module M(in x:bit,out y:bit){\r\n// 😀abc\r\ndrive y=😀\r\n}")
        issue, = self.diagnostics(uri, 1)
        self.assertEqual((issue["code"], issue["range"]), ("E_SYNTAX", span(2, 8, 10)))
        self.change(uri, 2, {"range": span(1, 5, 8), "text": "new"},
                    {"range": span(2, 8, 10), "rangeLength": 2, "text": "x"})
        self.assertEqual(self.diagnostics(uri, 2), [])
        self.change(uri, 2, {"text": "old"})
        self.rejected()
        self.change(uri, 3, {"range": span(1, 5, 8), "text": "partial"},
                    {"range": span(1, 4, 5), "text": "splits emoji"})
        self.rejected()
        opts = {"tabSize": 2, "insertSpaces": True}
        edit, = self.request("textDocument/formatting", textDocument=doc, options=opts)
        self.assertEqual(edit["newText"], "module M(in x: bit, out y: bit) {\r\n  // 😀new\r\n  drive y = x\r\n}")
        self.assertEqual(edit["range"]["end"], {"line": 3, "character": 1})
        self.change(uri, 4, {"text": edit["newText"]})
        self.assertEqual(self.diagnostics(uri, 4), [])
        self.assertEqual(self.request("textDocument/formatting", textDocument=doc, options=opts), [])
        self.close(uri)
        self.assertEqual(self.diagnostics(uri), [])
        self.send("textDocument/documentSymbol", {"textDocument": doc}, id=42)
        self.assertEqual(self.receive()["error"]["code"], -32602)
        self.shutdown()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_malformed_requests_and_recovery(self):
        self.start()
        for data, code in [(b"{", -32700), (b"\xff", -32700), (b"[]", -32600)]:
            self.raw(data)
            self.assertEqual(self.receive()["error"]["code"], code)
        self.send("unknown", id=9)
        self.assertEqual(self.receive()["error"]["code"], -32601)
        for uri in ("file:///tmp/%ff.xum", "file:///tmp/%x.xum", "file://remote/file.xum",
                    "file:///tmp/%00.xum", "https://localhost/doc.xdl", "file:///foo.xum?bad"):
            self.open(uri, "module X")
            self.rejected()
        self.open(self.uri, "module X(")
        self.assertEqual(self.diagnostics(self.uri, 1)[0]["code"], "E_SYNTAX")
        self.send("textDocument/formatting", {"textDocument": {"uri": self.uri},
                  "options": {"tabSize": 4, "insertSpaces": True}}, id=1)
        self.assertEqual(self.receive()["error"]["code"], -32602)
        self.shutdown()

    def test_bad_framing(self):
        for header in (b"Content-Length: -1", b"Content-Length: 1\r\nContent-Length: 1",
                       b"Content-Length: 20000000", b"Content-Length: 2"):
            result = subprocess.run([*EDITOR, "lsp", "--compiler", COMPILER],
                                    input=header + b"\r\n\r\n!", capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn(b"Traceback", result.stderr)

    def test_compiler_failure(self):
        self.start(compiler=self.root)
        self.open(self.uri, "module M(in x:bit,out q:bit){drive q=x}")
        self.assertEqual(self.diagnostics(self.uri, 1)[0]["code"], "E_EDITOR_CHECK")
        self.shutdown()

    def test_project_overlay_revert_and_scopes(self):
        top = self.root / "A.xum"
        leaf = self.root / "B.xum"
        source = "module Top(in d:bit,out q:bit){\nlet v=d\ninst u=Leaf(d=v)\ndrive q=u.q\n}\n"
        child = "module Leaf(in d:bit,out q:bit){\nlet v=d\ndrive q=v\n}\n"
        top.write_text(source)
        leaf.write_text(child)
        a, b = top.as_uri(), leaf.as_uri()
        manifest = self.root / "xumi.toml"
        manifest.write_text('version=1\ntop="Top"\nsource="A.xum"\nlibs=["B.xum"]\n'
                            '[tests]\nunused="script.jsonl"\n')
        script = self.root / "script.jsonl"
        script.write_text(f'#!/bin/sh\ntouch "{self.root}/marker"\n')
        script.chmod(0o755)
        self.start("--project", manifest)
        self.open(a, source)
        clean = self.diagnostics(a, 1)
        self.assertEqual(clean, [])
        self.open(b, child + "// let bogus = v\n")
        self.assertEqual((self.diagnostics(a, 1), self.diagnostics(b, 1)), ([], []))
        for uri, names, owner in [(a, ["Top", "d", "q", "v", "u"], "Top"),
                                  (b, ["Leaf", "d", "q", "v"], "Leaf")]:
            result = self.request("textDocument/documentSymbol", textDocument={"uri": uri})
            self.assertEqual([s["name"] for s in result], names)
            self.assertEqual(result[3]["containerName"], owner)
            self.assertEqual(result[3]["location"], {"uri": uri, "range": span(1, 4, 5)})
        bad = child.replace("q=v", "q=missing")
        self.change(b, 2, {"text": bad})
        self.assertEqual(self.diagnostics(a, 1), [])
        issue, = self.diagnostics(b, 2)
        self.assertEqual((issue["code"], issue["range"]), ("E_NAME", span(2, 8, 15)))
        self.assertEqual(issue["data"]["instance"], "Top.u")
        self.assertEqual(issue["relatedInformation"][0]["location"],
                         {"uri": a, "range": span(2, 5, 6)})
        self.assertIn(f"{top}:3:6", issue["message"])
        self.open(self.uri, child)
        self.assertEqual(self.diagnostics(self.uri, 1), [])
        self.change(b, 3, {"text": child})
        self.assertEqual((self.diagnostics(a, 1), self.diagnostics(b, 3)), (clean, []))
        self.change(b, 4, {"text": bad})
        self.assertEqual(self.diagnostics(a, 1), [])
        self.assertEqual(self.diagnostics(b, 4), [issue])
        self.close(b)
        self.assertEqual((self.diagnostics(b), self.diagnostics(a, 1)), ([], clean))
        # A rename requires both live buffers. Closing the caller must check
        # its disk content against the unsaved callee, including the new URI.
        self.open(b, child.replace("Leaf", "Renamed"))
        self.assertEqual(self.diagnostics(a, 1)[0]["code"], "E_MODULE")
        self.assertEqual(self.diagnostics(b, 1), [])
        self.change(a, 2, {"text": source.replace("Leaf", "Renamed")})
        self.assertEqual((self.diagnostics(a, 2), self.diagnostics(b, 1)), ([], []))
        self.close(a)
        self.assertEqual(self.diagnostics(a), [])
        self.assertEqual(self.diagnostics(a)[0]["code"], "E_MODULE")
        self.assertEqual(self.diagnostics(b, 1), [])
        self.close(b)
        self.assertEqual((self.diagnostics(b), self.diagnostics(a)), ([], []))
        self.shutdown()
        self.assertEqual((top.read_text(), leaf.read_text()), (source, child))
        self.assertFalse((self.root / "marker").exists())

    def test_packaged_project_and_timing(self):
        self.start("--project", "experiments/stage14/xumi.toml")
        top = Path("examples/round_robin/RoundRobinTx.xum").resolve()
        timing = top.with_name("board.xumt")
        uri = timing.as_uri()
        self.open(top.as_uri(), top.read_text())
        self.assertEqual(self.diagnostics(top.as_uri(), 1), [])
        self.open(uri, timing.read_text().replace("clk", "missing"))
        self.assertEqual(self.diagnostics(top.as_uri(), 1), [])
        issue, = self.diagnostics(uri, 1)
        self.assertEqual((issue["code"], issue["range"]), ("E_TIMING_TARGET", span(0, 32, 39)))
        self.assertEqual(issue["data"], {"instance": "RoundRobinTx", "params": {"DIV": 3}})
        self.change(uri, 2, {"text": timing.read_text()})
        self.assertEqual((self.diagnostics(top.as_uri(), 1), self.diagnostics(uri, 2)), ([], []))
        self.shutdown()

    def test_reserved_and_contextual_words(self):
        self.start()
        source = "module M(in d:bit,out q:bit){\nlet accept=d\ndrive q=accept\n}"
        self.open(self.uri, source)
        issue, = self.diagnostics(self.uri, 1)
        self.assertEqual((issue["code"], issue["range"]), ("E_NAME", span(1, 4, 10)))
        self.change(self.uri, 2, {"text": source.replace("accept", "rom")})
        self.assertEqual(self.diagnostics(self.uri, 2), [])
        self.shutdown()
