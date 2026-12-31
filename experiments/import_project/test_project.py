"""Real local-library builds. Each test edits its own relocated copy."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from experiments.example_history import ROOT as SNAPSHOT

from xdl_tools.project import ProjectError, build, resolve


COMPILER = Path(os.getenv("XDL_COMPILER", "target/release/xdl")).resolve()
DESIGN = Path(__file__).parent.resolve() / "design"
REFERENCE = DESIGN.parents[2] / "examples/stage10"


class DesignCase(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.root = shutil.copytree(DESIGN, self.work / "copied design")
        self.path = self.root / "xdl.toml"
        self.lock = self.path.with_suffix(".lock")
        self.cache = self.work / "cache"
        self.leaf = self.root / "math/detail/Leaf.xdl"
        self.index = self.root / "math/arithmetic.xdl"

    def cli(self, tool, *args, failure=None):
        command = [sys.executable, "-m", "xdl_tools." + tool, *args, "--compiler", COMPILER]
        result = subprocess.run(command, capture_output=True, timeout=150)
        if failure:
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(result.stdout)
            error = json.loads(result.stderr)
            self.assertEqual(error["code"], failure, error)
            return error
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)


class ImportBuilds(DesignCase):
    def compare(self, rebuilt, **options):
        hot = build(self.path, COMPILER, cache=self.cache, **options)
        cold = build(self.path, COMPILER, events=options.get("events", False))
        self.assertEqual(hot.artifacts, cold.artifacts)
        units = hot.report["units"]
        self.assertEqual({name for name, row in units.items() if row["state"] == "rebuilt"}, rebuilt)
        self.assertEqual({name: dict(row, state="rebuilt") for name, row in units.items()},
                         cold.report["units"])
        return hot

    def test_recursive_inventory_and_relocation(self):
        project = resolve(self.path, compiler=COMPILER)
        self.assertFalse(project.libs)
        self.assertEqual(len(project.imports), 6)
        expected = json.loads(self.lock.read_bytes())
        self.assertEqual(project.lock(), expected)
        self.assertFalse(expected["imports"]["math/detail/Spare.xdl"]["public"])
        self.assertEqual(expected["imports"]["Combine.xdl"]["library"], "Bits")
        data = self.cli("project", self.path, "--locked", "--inputs")
        self.assertEqual(data["lock"], expected)
        before = build(DESIGN / "xdl.toml", COMPILER, cache=self.cache)
        moved = self.compare(set())
        self.assertEqual(moved.artifacts, before.artifacts)
        top = project.source
        top.write_text("// Caller edits are not dependencies\n" + top.read_text())
        self.compare({"@root"}, locked=True)

    def test_sibling_library_switch_and_implicit_samples(self):
        directory = shutil.copytree(SNAPSHOT / "examples/imports", self.work / "examples/imports")
        stdlib = SNAPSHOT / "experiments/stdlib"
        shutil.copytree(stdlib / "trial", self.work / "experiments/stdlib/trial")
        shutil.copyfile(stdlib / "trial.xdl", self.work / "experiments/stdlib/trial.xdl")
        self.path = directory / "xdl.toml"
        for name, count in [("Widen", 4), ("AlarmPanel", 8), ("AudioMeter", 10), ("Widen", 4)]:
            with self.subTest(name=name):
                self.path.write_text(f'version=1\ntop="{name}"\nsource="{name}.xdl"\n'
                                     f'[tests]\nshort="{name}.jsonl"\n')
                revisiting = name == "Widen" and (directory / "xdl.lock").exists()
                result = self.compare(set() if revisiting else {"@root"}, write_lock=True)
                self.assertEqual(result.report["units"]["@root"]["traces"]["short"]["samples"], count)
                lock = json.loads((directory / "xdl.lock").read_bytes())
                self.assertIn("../../experiments/stdlib/trial.xdl", lock["imports"])
                if name == "AudioMeter":
                    definitions = result.artifacts["ir"]["definitions"]
                    modules = {v["module"] for v in definitions.values()}
                    self.assertIn("Samples$$Channel", modules)
                    self.assertIn("Alerts$$Channel", modules)

    def test_implicit_and_explicit_invalidation(self):
        self.lock.unlink()
        original = self.compare({"@root"})
        self.compare(set())
        leaf = self.leaf.read_text()
        self.leaf.write_text(leaf.replace("a +& b", "b +& a"))
        edited = self.compare({"@root"}, write_lock=True)
        self.assertNotEqual(original.artifacts["ir"], edited.artifacts["ir"])
        for file in [self.index, self.root / "math/detail/Spare.xdl", self.root / "bits.xdl"]:
            with self.subTest(name=file.name):
                file.write_text(file.read_text() + "\n// changed\n")
                with self.assertRaises(ProjectError) as caught:
                    build(self.path, COMPILER, cache=self.cache)
                self.assertEqual(caught.exception.code, "E_LOCK")
                self.assertEqual(caught.exception.context["changed"],
                                 ["imports", file.relative_to(self.root).as_posix(), "sha256"])
                self.compare({"@root"}, write_lock=True)
        self.compare(set())

    def test_events_failure_and_recovery(self):
        shutil.copyfile(REFERENCE / "events.jsonl", self.root / "events.jsonl")
        with self.path.open("a") as manifest:
            manifest.write('\n[tests]\noriginal = "events.jsonl"\n')
        first = self.compare({"@root"}, events=True)
        self.assertEqual(first.report["units"]["@root"]["traces"]["original"]["events"], 6)
        original = self.leaf.read_text()
        lock = self.lock.read_bytes()
        for replacement, code in [("missing +& b", "E_NAME"), ("a +& a", "E_MISMATCH")]:
            self.leaf.write_text(original.replace("a +& b", replacement))
            failures = []
            for cache in (None, self.cache):
                with self.assertRaises(ProjectError) as caught:
                    build(self.path, COMPILER, cache=cache, events=True, write_lock=True)
                self.assertEqual(caught.exception.code, code)
                failures.append(caught.exception.context["diagnostic"])
            self.assertEqual(failures[0], failures[1])
            if code == "E_MISMATCH":
                event = failures[0]["event"]
                self.assertEqual((event["index"], event["signal"], event["expected"], event["actual"]),
                                 (4, "sum", 29, 30))
            else:
                self.assertEqual(failures[0]["primary"]["file"], "math/detail/Leaf.xdl")
            self.assertEqual(lock, self.lock.read_bytes())
        self.assertEqual(len(list(self.cache.iterdir())), 1)
        self.leaf.write_text(original)
        self.compare(set(), events=True)

    def test_private_and_missing_library_files(self):
        source = self.root / "PipeAdd.xdl"
        original = source.read_text()
        source.write_text(original.replace("Arithmetic.Sum", "Arithmetic.Leaf"))
        self.cli("project", self.path, failure="E_VISIBILITY")
        source.write_text(original)
        self.compare({"@root"})
        self.leaf.unlink()
        with self.assertRaisesRegex(ProjectError, "Leaf.xdl"):
            build(self.path, COMPILER, cache=self.cache)

    def test_no_manifest_privilege_escalation(self):
        # A package-private file cannot become a local library module through an alias.
        private = self.root / "Private.xdl"
        private.write_text(self.leaf.read_text())
        (self.root / "Other.xdl").write_text("module Other(in d:bit,out q:bit){drive q=d}")
        (self.root / "other.toml").write_text(
            'version=1\ntop="Other"\nsource="Other.xdl"\nlibs=["Private.xdl"]\n'
            '[package]\nname="other"\nversion="1.0.0"\n')
        with self.path.open("a") as manifest:
            manifest.write('\n[dependencies]\nother={path="other.toml",version="1.0.0"}\n')
        self.index.write_text(self.index.read_text().replace("private Leaf", "export Leaf"))
        for alias in ("hardlink", "symlink"):
            self.leaf.unlink()
            if alias == "hardlink":
                self.leaf.hardlink_to(private)
            else:
                self.leaf.symlink_to(private)
            with self.assertRaises(ProjectError) as caught:
                build(self.path, COMPILER, write_lock=True)
            self.assertEqual(caught.exception.code, "E_VISIBILITY")
            self.assertEqual(caught.exception.context["provider"], "other")

    def test_shared_native_library_in_two_packages(self):
        declarations = []
        for name in ("Left", "Right"):
            (self.root / f"{name}.xdl").write_text(
                'import Arithmetic from "math/arithmetic.xdl"\n'
                f'module {name}(in a:uint[4], in b:uint[4], out y:uint[5]) {{\n'
                '    inst sum = Arithmetic.Sum(a=a,b=b)\n    drive y=sum.wide\n}\n')
            (self.root / f"{name}.toml").write_text(
                f'version=1\ntop="{name}"\nsource="{name}.xdl"\n'
                f'[package]\nname="{name}"\nversion="1.0.0"\n')
            declarations.append(f'{name}={{path="{name}.toml",version="1.0.0"}}')
        (self.root / "Top.xdl").write_text(
            'module Top(in x:uint[4], out y:uint[5]) {\n'
            '    inst l = Left(a=x,b=x)\n    inst r = Right(a=x,b=x)\n'
            '    drive y=l.y | r.y\n}\n')
        self.path.write_text('version=1\ntop="Top"\nsource="Top.xdl"\n[dependencies]\n'
                             + "\n".join(declarations))
        self.compare({"Left", "Right", "@root"}, write_lock=True)
        lock = json.loads(self.lock.read_bytes())["packages"]
        self.assertEqual(lock["Left"]["imports"], lock["Right"]["imports"])
        self.assertEqual(len(resolve(self.path, compiler=COMPILER).imports), 6)
        self.leaf.write_text("// moved\n" + self.leaf.read_text())
        self.cli("project", self.path, failure="E_LOCK")
        self.compare({"Left", "Right", "@root"}, write_lock=True)
        self.compare(set())
        self.path.write_text('version=1\ntop="Top"\nsource="Top.xdl"\nlibs=["Left.xdl","Right.xdl"]\n')
        # No import in Top itself. Both ordinary --lib files carry one.
        self.compare({"@root"}, write_lock=True)
        self.assertEqual(len(json.loads(self.lock.read_bytes())["imports"]), 6)
