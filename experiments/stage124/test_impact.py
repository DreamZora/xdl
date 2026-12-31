"""Drive actual framed LSP requests against Xumi's native structural comparison."""
from pathlib import Path
import shutil

from ..editor.test_server import LspClient, span

HERE = Path(__file__).resolve().parent
LEAF = "sample_stage.xum"
ORIGINAL = (HERE / "ports" / LEAF).read_text()
PIPELINED = ORIGINAL.replace("        next sample", "        reg delayed: uint[W] = 0\n        next sample").replace(
    "drive q = sample", "next delayed = sample\n        drive q = delayed")


class Impact(LspClient):
    def begin(self, mode="persistent"):
        shutil.copytree(HERE / "ports", self.root, dirs_exist_ok=True)
        self.path = self.root / LEAF
        self.uri = self.path.as_uri()
        self.start("--project", self.root / "xumi.toml", "--compiler-session", mode)
        self.open(self.uri, ORIGINAL)
        self.assertEqual(self.diagnostics(self.uri, 1), [])
        return self.baseline(1)

    def baseline(self, version):
        return self.request("xumi/hardwareBaseline", textDocument=dict(uri=self.uri, version=version))["baseline"]

    def diff(self, version, pin):
        return self.request("xumi/hardwareDiff", textDocument=dict(uri=self.uri, version=version), baseline=pin)

    def stale(self, version, pin):
        self.send("xumi/hardwareDiff", dict(textDocument=dict(uri=self.uri, version=version), baseline=pin), id=8)
        packet = self.receive()
        self.assertEqual((packet["id"], packet["error"]["code"]), (8, -32801))
        self.assertNotIn("result", packet)

    def test_persistent_shared_leaf(self):
        pin = self.begin()
        self.change(self.uri, 2, {"text": PIPELINED})
        self.assertEqual(self.diagnostics(self.uri, 2), [])
        self.stale(1, pin)
        report = self.diff(2, pin)
        self.assertEqual(report["baselineVersions"], {self.uri: 1})
        self.assertEqual(report["versions"], {self.uri: 2})
        self.assertEqual(report["status"], "ok")
        diff = report["diff"]
        self.assertTrue(diff["changed"])
        self.assertEqual(diff["old"]["metrics"]["register_bits"], 14)
        self.assertEqual(diff["new"]["metrics"]["register_bits"], 28)
        for name in ("left", "right"):
            self.assertEqual([diff[side]["outputs"][name]["latency"] for side in ("old", "new")], [1, 2])
        self.assertEqual(diff["new"]["outputs"]["busy"]["latency"], 0)
        self.assertTrue(diff["warnings"])
        inserted = [c for c in diff["changes"] if c["kind"] == "register" and not c["old"]]
        self.assertEqual({c["path"] for c in inserted}, {"readout.a.delayed", "readout.b.delayed"})
        self.assertEqual(len(inserted), 2)
        for change in inserted:
            item = change["new"]
            self.assertEqual(item["source"], str(self.path))
            self.assertEqual(item["location"]["uri"], self.uri)
            self.assertEqual(item["location"]["range"]["start"], dict(line=3, character=12))
        self.assertNotIn("/xumi-diff-", str(report))
        self.assertEqual(set(report["edit"]["rebuilt"]), {"readout", "sample_stage$W$7"})
        self.assertEqual(report["edit"]["reused"], ["activity$W$7"])
        self.assertEqual(self.diff(2, pin), report)

        self.change(self.uri, 3, {"text": PIPELINED.replace("= din", "= absent")})
        issue, = self.diagnostics(self.uri, 3)
        self.assertEqual(issue["code"], "E_NAME")
        self.assertEqual(issue["data"]["instance"], "readout.a")
        invalid = self.diff(3, pin)
        self.assertEqual(invalid["status"], "invalid")
        self.assertNotIn("diff", invalid)
        self.assertEqual(invalid["diagnostics"], [dict(uri=self.uri, diagnostic=issue)])

        self.change(self.uri, 4, {"text": PIPELINED})
        self.assertEqual(self.diagnostics(self.uri, 4), [])
        self.assertEqual(self.diff(4, pin)["diff"], diff)
        self.change(self.uri, 5, {"text": ORIGINAL})
        self.assertEqual(self.diagnostics(self.uri, 5), [])
        self.assertFalse(self.diff(5, pin)["diff"]["changed"])
        self.assertEqual(self.path.read_text(), ORIGINAL)
        self.shutdown()

    def test_repin_invalidates_old_token_and_uses_live_text(self):
        pin = self.begin("snapshot")
        self.change(self.uri, 2, {"text": PIPELINED})
        self.assertEqual(self.diagnostics(self.uri, 2), [])
        updated = self.baseline(2)
        self.stale(2, pin)
        self.change(self.uri, 3, {"text": ORIGINAL})
        self.assertEqual(self.diagnostics(self.uri, 3), [])
        diff = self.diff(3, updated)["diff"]
        self.assertEqual(diff["old"]["metrics"]["register_bits"], 28)
        self.assertEqual(diff["new"]["metrics"]["register_bits"], 14)
        self.shutdown()

    def test_changed_disk_inputs_and_reopened_files(self):
        pin = self.begin()
        for name in ("activity.xum", LEAF, "xumi.toml", "xumi.lock"):
            path = self.root / name
            text = path.read_bytes() if path.exists() else None
            path.write_bytes((text or b"") + b"\n")
            self.stale(1, pin)
            if text is None:
                path.unlink()
            else:
                path.write_bytes(text)
        self.close(self.uri)
        self.assertEqual(self.diagnostics(self.uri), [])
        self.open(self.uri, ORIGINAL)
        self.assertEqual(self.diagnostics(self.uri, 1), [])
        self.stale(1, pin)
        self.shutdown()

    def test_new_file_and_comment_only_edit(self):
        self.start()
        source = "module t(in data: bit, out q: bit) { drive q = data }"
        self.open(self.uri, source)
        self.assertEqual(self.diagnostics(self.uri, 1), [])
        pin = self.baseline(1)
        self.change(self.uri, 2, {"range": span(0, 0, 0), "text": "// 😀\r\n"})
        self.assertEqual(self.diagnostics(self.uri, 2), [])
        self.assertFalse(self.diff(2, pin)["diff"]["changed"])
        self.assertFalse(list(self.root.iterdir()))
        self.shutdown()

    def test_repin_after_repairing_a_closed_dependency(self):
        pin = self.begin()
        dependency = self.root / "activity.xum"
        original = dependency.read_text()
        dependency.write_text(original.replace("data !=", "ghost !="))
        self.change(self.uri, 2, {"text": ORIGINAL})
        error, = self.diagnostics(dependency.as_uri())
        self.assertEqual(error["code"], "E_NAME")
        self.assertEqual(self.diagnostics(self.uri, 2), [])
        self.stale(2, pin)
        dependency.write_text(original)
        report = self.diff(2, self.baseline(2))
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["diagnostics"], [])
        self.assertFalse(report["diff"]["changed"])
        self.shutdown()

    def test_transitive_project_and_timing_origins(self):
        shutil.copytree(HERE.parent / "logical_project/workspace", self.root, dirs_exist_ok=True)
        self.start("--project", self.root / "xumi.toml", "--compiler-session", "persistent")
        for name, old, new, kind, expected in (
                ("normal/Add.xum", "a +& b", "a +& a", "driver",
                 ["PipeAdd.carry.op.add.cell.wide", "PipeAdd.narrow.op.add.cell.wide"]),
                ("io.xumt", "10ns", "8ns", "clock_constraint", ["PipeAdd.clk"])):
            path = self.root / name
            self.uri = path.as_uri()
            self.open(self.uri, path.read_text())
            self.assertEqual(self.diagnostics(self.uri, 1), [])
            pin = self.baseline(1)
            self.change(self.uri, 2, dict(text=path.read_text().replace(old, new)))
            self.assertEqual(self.diagnostics(self.uri, 2), [])
            changes = self.diff(2, pin)["diff"]["changes"]
            self.assertEqual(sorted(c["path"] for c in changes), expected)
            for change in changes:
                self.assertEqual(change["kind"], kind)
                self.assertEqual(change["new"]["location"]["uri"], self.uri)
            self.close(self.uri)
            self.assertEqual(self.diagnostics(self.uri), [])
        self.shutdown()

    def test_explicit_logical_library_and_image(self):
        (self.root / "xumi.toml").write_text('version = 1\ntop = "play"\nsource = "play.xum"\n'
                                             'library_roots = ["lib"]\n[images]\nCODE="body.hex"\n')
        top = self.root / "play.xum"
        top.write_text("import util.bits as B\nmodule play(in clk: clock, in rst: bit, in addr: uint[2], out q: bit) {\n"
                       "  sync rising(clk) reset high(rst) {\n"
                       "    rom table: uint[8] depth 3 init CODE\n"
                       "    port value = read_now(table, addr)\n"
                       "    inst reader = B.pick(word = value)\n    drive q = reader.q\n  }\n}\n")
        (self.root / "body.hex").write_text("00\n01\n02\n")
        lib = self.root / "lib/util"
        lib.mkdir(parents=True)
        (lib / "bits.xum").write_text('library bits { export pick from "pick.xum" }')
        leaf = lib / "pick.xum"
        code = "module pick(in word:uint[8],out q:bit){drive q=bit_at(word,0)}"
        leaf.write_text(code)
        self.uri = leaf.as_uri()
        self.start("--project", self.root / "xumi.toml")
        self.open(self.uri, code)
        self.assertEqual(self.diagnostics(self.uri, 1), [])
        pin = self.baseline(1)
        self.change(self.uri, 2, dict(text=code.replace("word,0", "word,1")))
        self.assertEqual(self.diagnostics(self.uri, 2), [])
        report = self.diff(2, pin)
        self.assertEqual(report["diff"]["new"]["metrics"]["rom_bits"], 24)
        self.assertTrue(any(c["path"] == "play.reader.q" for c in report["diff"]["changes"]))
        (self.root / "body.hex").write_text("00\n02\n03\n")
        self.stale(2, pin)
        self.shutdown()
