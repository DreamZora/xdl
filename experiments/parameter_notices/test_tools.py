"""Use a candidate XUMI_COMPILER to run project, catalog, and live editor checks."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from xumi_tools.editor.server import Server
from xumi_tools.editor.syntax import format_text
from xumi_tools.notices import parameter_notices
from xumi_tools.project import build, resolve
from xumi_tools.project.build import _hash

XUMI = Path(os.environ.get("XUMI_COMPILER", "target/release/xumi")).resolve()
CODE = "N_UNVERIFIED_PARAMS"
LEAF = """module Demo[W:pos=8](in d:uint[W],out q:uint[W])
where W<=64
@verified(W==8,W>=1) @verified(W==16)
{ drive q=d }
"""
TOP = """module Pair(in a:uint[9],in b:uint[10],out u:uint[9],out v:uint[10]) {
    inst first=Demo[W=9](d=a)
    inst second=Demo[W=10](d=b)
    drive u=first.q
    drive v=second.q
}
"""


class NoticeProtocol(unittest.TestCase):
    def test_absent_or_well_formed_only(self):
        self.assertFalse(parameter_notices({}))
        valid = dict(code=CODE, message="unverified", module="Demo", instance="Top.a",
                     parameters={"W": 10}, source="Demo.xum", at=dict(line=1, column=2, end_column=3))
        self.assertEqual(parameter_notices(dict(notices=[valid])), [valid])
        for bad in (None, [], {}, [None], [dict(valid, at={})], [dict(valid, code="E_PARAM")],
                    [dict(valid, parameters={"W": True})], [dict(valid, source="")]):
            with self.assertRaises(ValueError):
                parameter_notices(dict(notices=bad))


@unittest.skipUnless(XUMI.is_file(), "build xumi or set XUMI_COMPILER")
class ToolNotices(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / '带 空格'
        package = self.root / "parts"
        package.mkdir(parents=True)
        self.leaf = package / "Demo.xum"
        self.leaf.write_text(LEAF)
        (package / "xumi.toml").write_text("""version=1
top="Demo"
source="Demo.xum"
[package]
name="parts"
version="1.0.0"
[params]
W=12
""")
        self.top = self.root / "Pair.xum"
        self.top.write_text(TOP)
        self.manifest = self.root / "xumi.toml"
        self.manifest.write_text("""version=1
top="Pair"
source="Pair.xum"
[dependencies]
parts={path="parts/xumi.toml",version="1.0.0"}
[tests]
one="test.jsonl"
""")
        (self.root / "test.jsonl").write_text('{"inputs":{"a":12,"b":800},"expect":{"u":12,"v":800}}\n')
        self.cache = self.base / "cache"

    def cli(self, tool, *args, ok=True):
        cmd = [sys.executable, "-m", "xumi_tools", tool, *args, "--compiler", XUMI]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
        self.assertEqual(proc.returncode, 0 if ok else 1, proc.stderr)
        return proc

    def test_cached_locked_relocated_and_selected_dependency(self):
        cold = self.cli("project", self.manifest, "--cache", self.cache, "--write-lock")
        report = json.loads(cold.stdout)
        expected = {"parts": [("Demo", 12)], "@root": [("Pair.first", 9), ("Pair.second", 10)]}
        for name, calls in expected.items():
            unit = report["units"][name]
            self.assertEqual(unit["state"], "rebuilt")
            self.assertEqual([(n["instance"], n["parameters"]["W"]) for n in unit["notices"]], calls)
            for n in unit["notices"]:
                self.assertEqual((n["code"], n["source"], n["at"]["line"]),
                                 (CODE, "parts/Demo.xum", 3))
        self.assertEqual(cold.stderr.count(f"{self.leaf}:3:"), 3)
        self.assertEqual(len(cold.stderr.splitlines()), 3)
        self.assertNotIn("xumi-project-", cold.stdout + cold.stderr)
        lock = self.root / "xumi.lock"
        self.assertNotIn(CODE, lock.read_text())
        copied = self.base / "other"
        self.root.rename(copied)
        hot = self.cli("project", copied / "xumi.toml", "--cache", self.cache, "--locked")
        self.assertEqual(cold.stderr.replace(str(self.root), str(copied)), hot.stderr)
        for unit in report["units"].values():
            unit["state"] = "reused"
        self.assertEqual(report, json.loads(hot.stdout))
        dep = self.cli("project", copied / "xumi.toml", "--unit", "parts", "--cache", self.cache,
                       "--locked", "--emit", "v")
        self.assertIn("module Demo", dep.stdout)
        self.assertNotIn(CODE, dep.stdout)
        self.assertEqual(dep.stderr.count(f"{copied}/parts/Demo.xum:3:"), 1)
        path = copied / "parts/Demo.xum"
        path.write_text(LEAF.replace("W==8", "W==9"))
        broken = self.cli("project", copied / "xumi.toml", "--cache", self.cache, "--locked", ok=False)
        self.assertEqual(json.loads(broken.stderr)["code"], "E_LOCK")
        self.assertFalse(broken.stdout)

    def test_new_coverage_events_and_test_failure(self):
        old = build(self.manifest, XUMI, write_lock=True, cache=self.cache, events=True)
        for name, count in (("parts", 1), ("@root", 2)):
            self.assertEqual(len(old.report["units"][name]["notices"]), count)
        self.leaf.write_text(LEAF.replace("W==8", "W<=12"))
        changed = build(self.manifest, XUMI, write_lock=True, cache=self.cache, events=True)
        for unit in changed.report["units"].values():
            self.assertEqual(unit["state"], "rebuilt")
            self.assertNotIn("notices", unit)
        self.leaf.write_text(LEAF)
        (self.root / "test.jsonl").write_text('{"inputs":{"a":12,"b":800},"expect":{"u":0,"v":800}}\n')
        lock = self.root / "xumi.lock"
        previous = lock.read_bytes()
        rejected = self.cli("project", self.manifest, "--write-lock", ok=False)
        self.assertEqual(json.loads(rejected.stderr)["code"], "E_MISMATCH")
        self.assertEqual(lock.read_bytes(), previous)

    def test_old_silent_cache_cannot_hide_a_notice(self):
        first = build(self.manifest, XUMI, write_lock=True, cache=self.cache)
        for unit in first.report["units"].values():
            path = self.cache / (unit["key"] + ".json")
            row = json.loads(path.read_bytes())
            del row["result"]["notices"]
            row["sha256"] = _hash([unit["key"], row["result"]])
            path.write_text(json.dumps(row))
        again = build(self.manifest, XUMI, cache=self.cache, locked=True)
        self.assertEqual(first.report, again.report)
        hot = build(self.manifest, XUMI, cache=self.cache, locked=True)
        for name, unit in hot.report["units"].items():
            self.assertEqual(unit["state"], "reused")
            self.assertEqual(unit["notices"], first.report["units"][name]["notices"])

    def test_explicit_library_root_and_catalog(self):
        directory = self.root / "parts"
        index = directory / "caps.xum"
        index.write_text('library Caps { export Demo from "Demo.xum" }')
        self.manifest.write_text('version=1\ntop="Pair"\nsource="Pair.xum"\nlibrary_roots=["parts"]\n')
        self.top.write_text("""import caps as C
module Pair(in d:uint[10],out u:uint[9],out v:uint[10]) {
    for i in 2 {
        inst lane[i]=C.Demo[W=9+i](d=slice(d,8+i,0))
    }
    drive u=lane[0].q
    drive v=lane[1].q
}
""")
        out = self.cli("project", self.manifest, "--write-lock")
        self.assertEqual(out.stderr.count(f"{self.leaf}:3:"), 2)
        notices = json.loads(out.stdout)["units"]["@root"]["notices"]
        self.assertEqual([n["module"] for n in notices], ["caps.Demo", "caps.Demo"])
        self.assertEqual([n["instance"] for n in notices], ["Pair.lane[0]", "Pair.lane[1]"])
        self.assertNotIn("$", out.stderr)
        inputs = self.cli("project", self.manifest, "--inputs", "--locked")
        self.assertFalse(inputs.stderr)
        self.assertEqual(json.loads(inputs.stdout)["status"], "not_run")
        opts = ("show", "caps.Demo", "--library", f"caps={index}", "--json", "-P")
        for w in (8, 9, 16):
            result = self.cli("catalog", *opts, f"W={w}")
            self.assertEqual(result.stderr.count(f"{self.leaf}:3:"), int(w == 9))
            self.assertEqual(json.loads(result.stdout)["signature"]["parameters"], {"W": w})
            self.assertNotIn(CODE, result.stdout)
        rejected = self.cli("catalog", *opts, "W=65", ok=False)
        self.assertIn("E_CONSTRAINT", json.loads(rejected.stderr)["message"])
        self.assertNotIn(CODE, rejected.stderr)

    def test_editor_clears_live_notices_and_preserves_declaration(self):
        formatted = format_text(LEAF)
        self.assertIn("@verified(W == 8, W >= 1) @verified(W == 16)", formatted)
        self.assertEqual(format_text(formatted), formatted)
        for mode in ("process", "persistent"):
            with self.subTest(mode=mode):
                server = Server(XUMI, resolve(self.manifest), compiler_session=mode)
                self.addCleanup(server.session.close)
                def publish(method, version, text):
                    item = dict(uri=self.leaf.as_uri(), version=version)
                    params = dict(textDocument=item)
                    if method == "didOpen":
                        item["text"] = text
                    else:
                        params["contentChanges"] = [dict(text=text)]
                    with patch.object(server, "publish") as send:
                        server.document("textDocument/" + method, params)
                    sent = [call.args[1] for call in send.call_args_list if call.args[0] == self.leaf]
                    self.assertEqual(len(sent), 1)
                    return sent[0]
                notices = publish("didOpen", 1, formatted)
                self.assertEqual([n["data"]["instance"] for n in notices], ["Pair.first", "Pair.second"])
                for n in notices:
                    self.assertEqual((n["severity"], n["code"]), (3, CODE))
                    self.assertEqual(n["range"]["start"]["line"], 2)
                    self.assertNotIn("xumi-buffer-", n["message"])
                error, = publish("didChange", 2, formatted.replace("W <= 64", "W <= 8"))
                self.assertEqual((error["severity"], error["code"]), (1, "E_CONSTRAINT"))
                self.assertEqual(publish("didChange", 3, formatted.replace("W == 8", "W <= 10")), [])
                self.assertEqual(len(publish("didChange", 4, formatted)), 2)
