"""Check the on-disk graph, editor snapshots, replay and project publication."""
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

from xumi_tools.project import ProjectError, build


XUMI = Path(os.environ.get("XUMI_COMPILER", "target/release/xumi")).resolve()
FIXTURE = Path(__file__).resolve().parent/"fixture"
KEYS = {"common.src": "first.xum"}


@skipUnless(XUMI.is_file(), "build the Rust compiler first")
class Imports(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.src = Path(shutil.copytree(FIXTURE, self.work/"src"))
        self.manifest = self.src/"xumi.toml"
        self.cache = self.work/"cache"
        self.lock = self.src/"xumi.lock"

    def invoke(self, *args, requests=(), status=0):
        stream = "".join(json.dumps(req)+"\n" for req in requests)
        run = subprocess.run([XUMI, *args], cwd=self.src, input=stream,
                             text=True, capture_output=True, timeout=15)
        self.assertEqual(run.returncode, status, run.stderr or run.stdout[:600])
        return run

    def compare(self, state, *, update=False):
        hot = build(self.manifest, XUMI, cache=self.cache, write_lock=update, locked=not update)
        cold = build(self.manifest, XUMI, locked=True)
        self.assertEqual(hot.artifacts, cold.artifacts)
        report = hot.report["units"]["@root"]
        self.assertEqual(report["traces"]["both"]["checked"], 2)
        self.assertEqual(report["state"], state)
        self.assertEqual(dict(report, state="rebuilt"), cold.report["units"]["@root"])
        return hot

    def test_cache_never_publishes_a_failed_edit(self):
        original = self.compare("rebuilt", update=True)
        self.compare("reused")
        lock = self.lock.read_bytes()
        imports = json.loads(lock)["imports"]
        self.assertEqual(len(imports), 6)
        self.assertEqual(imports["BaseCell.xum"]["key"], "common.src")
        self.assertNotIn("key", imports["WrapCell.xum"])

        top = self.src/"Top.xum"
        lines = top.read_text().splitlines(keepends=True)
        top.write_text("".join([lines[1], lines[0], *lines[2:]]))
        self.assertEqual(self.compare("rebuilt").artifacts["ir"], original.artifacts["ir"])
        self.compare("reused")
        self.assertEqual(self.lock.read_bytes(), lock)

        leaf = self.src/"BaseCell.xum"
        old = leaf.read_text()
        leaf.write_text(old.replace("!d", "d"))
        snapshot = {p: p.read_bytes() for p in self.cache.glob("*.json")}
        for cache in (None, self.cache):
            for update, expected in ((False, "E_LOCK"), (True, "E_MISMATCH")):
                with self.assertRaises(ProjectError) as error:
                    build(self.manifest, XUMI, cache=cache, write_lock=update, locked=not update)
                self.assertEqual(error.exception.code, expected)
        self.assertEqual(self.lock.read_bytes(), lock)
        self.assertEqual({p: p.read_bytes() for p in self.cache.glob("*.json")}, snapshot)
        vectors = self.src/"both.jsonl"
        lines = vectors.read_text().splitlines()
        changed = []
        for raw in lines:
            row = json.loads(raw)
            row["expect"] = dict(direct=row["inputs"]["d"], via=1-row["inputs"]["d"])
            changed.append(json.dumps(row))
        vectors.write_text("\n".join(changed)+"\n")
        edited = self.compare("rebuilt", update=True)
        self.assertNotEqual(edited.artifacts["sv"], original.artifacts["sv"])
        self.compare("reused")
        leaf.write_text(old)
        shutil.copyfile(FIXTURE/"both.jsonl", vectors)
        self.compare("reused", update=True)
        self.assertEqual(self.lock.read_bytes(), lock)

    def test_capture_keeps_the_inner_import_and_recovery_reuses_the_plan(self):
        request = dict(version=1, top="Top.xum", libraries=KEYS, sim="both.jsonl")
        missing = dict(version=1, top="Top.xum", capture=True)
        stream = self.invoke("--session-v1", requests=[request, missing, request], status=1)
        first, failure, recovered = map(json.loads, stream.stdout.splitlines())
        self.assertEqual(first["trace"], recovered["trace"])
        self.assertEqual(recovered["rebuilt"], [])
        self.assertTrue(recovered["plan_reused"])
        diagnostic = failure["diagnostic"]
        self.assertEqual(diagnostic["code"], "E_IMPORT")
        self.assertEqual(diagnostic["primary"]["file"], "WrapCell.xum")
        self.assertEqual(len(failure["bundle"]["files"]), 7)
        bundle = self.work/"bundle.json"
        bundle.write_text(json.dumps(failure["bundle"]))
        self.invoke("--replay-bundle", bundle, "--verify-files")
        shutil.rmtree(self.src)
        self.src.mkdir()
        replay = self.invoke("--replay-bundle", bundle)
        self.assertEqual(json.loads(replay.stdout)["diagnostic"], diagnostic)

    @skipUnless(all(shutil.which(tool) for tool in ("yosys", "iverilog", "vvp")), "needs EDA tools")
    def test_distinct_cells_survive_all_four_backends(self):
        def run(*cmd):
            return subprocess.run(cmd, cwd=self.src, capture_output=True, text=True,
                                  timeout=30, check=True).stdout

        bench = FIXTURE.parent/"bench.sv"
        for fmt in ("sv", "v", "rtlil", "gates"):
            with self.subTest(fmt=fmt):
                self.invoke("Top.xum", "--library", "common.src=first.xum", "--emit", fmt, "-o", fmt)
                reader = {"sv": "read_verilog -sv", "v": "read_verilog"}.get(fmt, "read_rtlil")
                run("yosys", "-qp", f"{reader} {fmt}; hierarchy -check -top Top; proc; "
                    "check -assert; write_verilog -noattr before.v; synth -top Top -flatten; "
                    "check -assert; write_verilog -noattr after.v")
                for file in (fmt if fmt in ("sv", "v") else "before.v", "after.v"):
                    run("iverilog", "-g2012", "-s", "tb", "-o", "sim", file, bench)
                    self.assertEqual(run("vvp", "sim").strip(), "PASS")

    @skipUnless(os.name == "posix", "requires directory symlinks")
    def test_recursive_directory_alias_stops_at_the_first_repeated_index(self):
        (self.src/"loop").symlink_to(".", target_is_directory=True)
        wrap = self.src/"Wrap.xum"
        wrap.write_text('import Host from "loop/host.xum"\n'+wrap.read_text())
        cli = self.invoke("Top.xum", "--library", "common.src=first.xum", "--emit", "sources", status=1)
        self.assertIn("E_LIBRARY", cli.stderr)
        session = self.invoke("--session-v1", requests=[dict(version=1, top="Top.xum", libraries=KEYS)],
                              status=1)
        error = json.loads(session.stdout)["diagnostic"]
        self.assertEqual(error["code"], "E_REQUEST")
        for message in (cli.stderr, error["message"]):
            self.assertIn('source "loop/host.xum" aliases "host.xum"', message)
            self.assertNotIn("loop/loop", message)
