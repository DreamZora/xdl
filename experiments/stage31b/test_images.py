"""Exercise the manifest, compiler and lock with real ROM inputs."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.project import ProjectError, build, check_boundaries, digest, resolve
from xumi_tools.project.sources import images_match

ROOT = Path(__file__).resolve().parents[2]
COMPILER = Path(os.environ.get("XUMI_COMPILER", ROOT / "target/release/xumi")).resolve()
ROM = ROOT / "examples/storage"
MANIFEST = '''version = 1
top = "Rom"
source = "rom.xum"
[images]
CODE = "rom.hex"
[tests]
read = "rom.jsonl"
'''


class Fixture(unittest.TestCase):
    def setUp(self):
        space = TemporaryDirectory()
        self.addCleanup(space.cleanup)
        self.root = Path(space.name).resolve()
        self.manifest = self.root / "xumi.toml"
        self.manifest.write_text(MANIFEST)
        self.image = self.root / "rom.hex"
        self.cache = self.root / "cache"
        self.lock = self.root / "xumi.lock"
        for ext in ("xum", "hex", "jsonl"):
            shutil.copyfile(ROM / f"rom.{ext}", self.root / f"rom.{ext}")

    def reject(self, action, code, *args, **kwargs):
        with self.assertRaises(ProjectError) as raised:
            action(*args, **kwargs)
        self.assertEqual(raised.exception.code, code, str(raised.exception))
        return raised.exception.context

    def compile(self, **kwargs):
        return build(self.manifest, COMPILER, cache=self.cache, events=True, **kwargs)

    def tool(self, name, *args, error=None):
        run = subprocess.run([sys.executable, "-m", "xumi_tools", name, self.manifest,
                              "--compiler", COMPILER, *args], capture_output=True,
                             cwd=ROOT, timeout=90, text=True)
        expected_status = {"timing": 2}.get(name, 1) if error else 0
        self.assertEqual(run.returncode, expected_status, run.stderr)
        if error:
            self.assertEqual(json.loads(run.stderr)["code"], error, run.stderr)
        else:
            return json.loads(run.stdout)


class InputChecks(Fixture):
    def test_link_without_duplicate_name(self):
        (self.root / "current").symlink_to(self.image.name)
        (self.root / "folder").symlink_to(".", target_is_directory=True)
        for link in ("current", "folder/rom.hex"):
            self.manifest.write_text(MANIFEST.replace("rom.hex", link))
            self.reject(resolve, "E_IMAGE", self.manifest)

    def test_exact_map_of_elaborated_images(self):
        bank = {"memories": {"rom": {"image": "DATA"}, "ram": {"image": None}}}
        ir = {"format": "xumi-project-v1", "definitions": {"A": {}, "B": bank}}
        declared = {"DATA": "one", "EXTRA": "two"}
        active = {"DATA": "one"}
        self.assertTrue(images_match(ir, active, declared))
        for bad in ({}, {"DATA": "two"}, declared, {"EXTRA": "two"}):
            self.assertFalse(images_match(ir, bad, declared))
        self.assertFalse(images_match(ir, active, {}))

    def test_relative_and_exact_name(self):
        self.image.rename(self.root / "my words.mem")
        self.manifest.write_text(MANIFEST.replace("rom.hex", "my words.mem"))
        project = resolve(self.manifest)
        self.assertEqual(project.image_paths(), {"CODE": "my words.mem"})
        self.assertEqual(project.lock()["images"]["CODE"],
                         dict(path="my words.mem", sha256=digest(self.root / "my words.mem")))

    def test_bad_bindings(self):
        for binding, code in (('CODE = 2', 'E_IMAGE'), ('CODE = ""', 'E_IMAGE'),
                              ('"a.b" = "rom.hex"', 'E_IMAGE'), ('"é" = "rom.hex"', 'E_IMAGE'),
                              ('CODE = "missing"', 'E_INPUT'), ('CODE = "."', 'E_INPUT'),
                              (f'CODE = "{self.image}"', 'E_IMAGE'),
                              ('CODE = "rom.hex"\nCODE = "rom.hex"', 'E_MANIFEST')):
            with self.subTest(binding=binding):
                self.manifest.write_text(MANIFEST.replace('CODE = "rom.hex"', binding))
                self.reject(resolve, code, self.manifest)

    def test_aliases_before_copy(self):
        (self.root / "input").hardlink_to(self.root / "rom.xum")
        (self.root / "duplicate").hardlink_to(self.image)
        (self.root / "link").symlink_to(self.image)
        for path in ("input", "duplicate", "link", "rom.hex", "rom.xum", "rom.jsonl", "xumi.toml"):
            with self.subTest(path=path):
                self.manifest.write_text(MANIFEST.replace("[tests]", f'OTHER = "{path}"\n[tests]'))
                self.reject(resolve, "E_IMAGE", self.manifest)

    def test_dependency_merge(self):
        # Same logical name and same file may be shared. Resolving alone never elaborates.
        for package in ("a", "b"):
            (self.root / f"{package}.xum").write_text("")
            (self.root / f"{package}.toml").write_text(f'''version = 1
source = "{package}.xum"
top = "{package}"
[package]
name = "{package}"
version = "1.0.0"
[images]
CODE = "rom.hex"
''')
        self.manifest.write_text(MANIFEST.split("[images]")[0] + "[dependencies]\n" + "".join(
            f'{key} = {{ version = "1.0.0", path = "{key}.toml" }}\n' for key in "ab"))
        project = resolve(self.manifest)
        self.assertEqual(project.images, {"CODE": self.image})
        self.assertNotIn("images", project.lock())
        self.assertIn("images", project.lock()["packages"]["b"])
        b = self.root / "b.toml"
        shutil.copyfile(self.image, self.root / "copy.hex")
        b.write_text(b.read_text().replace("rom.hex", "copy.hex"))
        self.reject(resolve, "E_IMAGE", self.manifest)


@unittest.skipUnless(COMPILER.is_file(), "build xumi release or set XUMI_COMPILER")
class Replay(Fixture):
    def test_locked_events_and_direct_output(self):
        built = self.compile(write_lock=True)
        self.assertEqual(built.report["units"]["@root"]["traces"]["read"]["checked"], 5)
        for target in ("ir", "sv", "v", "timing", "signature"):
            data = subprocess.check_output([COMPILER, "rom.xum", "--image", "CODE=rom.hex",
                                            "--emit", target], cwd=self.root, text=True)
            self.assertEqual(built.artifacts[target], data if target in ("sv", "v") else json.loads(data))
        self.assertEqual(self.compile(locked=True).report["units"]["@root"]["state"], "reused")
        self.assertEqual(self.tool("project", "--locked", "--inputs")["lock"],
                         json.loads(self.lock.read_bytes()))

    def test_changed_image_is_checked_before_cache_and_failures_are_atomic(self):
        clean = self.compile(write_lock=True)
        old_lock = self.lock.read_bytes()
        previous = {p.name: digest(p) for p in self.cache.iterdir() if p.is_file()}
        old = self.image.read_bytes()
        self.image.write_text("0a\n100\nff\n")
        context = self.reject(self.compile, "E_LOCK", locked=True)
        self.assertEqual(context["changed"], ["images", "CODE", "sha256"])
        fault = self.reject(self.compile, "E_IMAGE", write_lock=True)["diagnostic"]
        self.assertEqual((fault["primary"]["file"], fault["primary"]["line"]), ("rom.hex", 2))
        self.assertEqual(fault["secondary"]["file"], "rom.xum")
        self.image.write_text("01\na5\nff\n")
        self.reject(self.compile, "E_MISMATCH", write_lock=True)
        self.assertEqual(self.lock.read_bytes(), old_lock)
        self.assertEqual({p.name: digest(p) for p in self.cache.iterdir() if p.is_file()}, previous)
        self.image.write_bytes(old)
        self.assertEqual(self.compile(locked=True).artifacts, clean.artifacts)
        self.assertEqual(self.compile().report["units"]["@root"]["state"], "reused")

    def test_move_repin_and_restore(self):
        first = self.compile(write_lock=True)
        shutil.copyfile(self.image, self.root / "copy.hex")
        self.manifest.write_text(MANIFEST.replace("rom.hex", "copy.hex"))
        self.assertEqual(self.reject(self.compile, "E_LOCK")["changed"], ["images", "CODE", "path"])
        second = self.compile(write_lock=True)
        self.assertEqual(first.artifacts, second.artifacts)
        self.assertNotEqual(first.report["units"]["@root"]["key"], second.report["units"]["@root"]["key"])
        self.manifest.write_text(MANIFEST)
        self.assertEqual(self.compile(write_lock=True).report["units"]["@root"]["state"], "reused")

    def test_reject_lock_as_image(self):
        self.lock.write_bytes(self.image.read_bytes())
        self.manifest.write_text(MANIFEST.replace("rom.hex", "xumi.lock"))
        self.reject(self.compile, "E_LOCK", write_lock=True)
        self.assertEqual(self.lock.read_bytes(), self.image.read_bytes())

    def test_resource_source_and_stale_binding(self):
        self.compile(write_lock=True)
        data = self.tool("resources", "--events")
        self.assertEqual(data["inputs"]["images"], {"CODE": digest(self.image)})
        self.assertEqual(data["inputs"]["image_files"], {"CODE": "rom.hex"})
        self.tool("resources", "--events", "--image", "CODE=rom.hex", error="E_INPUT")
        self.image.write_text("0a\nA5\nff\n")
        self.tool("resources", "--events", error="E_LOCK")
        self.compile(write_lock=True)
        report = self.root / "prior.json"
        report.write_text(json.dumps(data))
        self.tool("resources", "--events", "--verify-report", report, error="E_STALE_REPORT")

    def prepare_ram(self):
        files = ROOT / "experiments/stage15"
        for name in ("Ram.xum", "ram.xumt"):
            shutil.copyfile(files / name, self.root / name)
        ram = self.root / "Ram.xum"
        ram.write_text(ram.read_text().replace("depth D", "depth D init DATA"))
        self.manifest.write_text((files / "xumi.toml").read_text().split("[tests]")[0]
                                 + '[images]\nDATA = "rom.hex"\n')
        self.image.write_text("3\n0\n")

    def test_unused_binding_is_locked_but_absent_from_map(self):
        self.prepare_ram()
        spare = self.root / "extra.mem"
        spare.write_text("1\n0\n")
        self.manifest.write_text(self.manifest.read_text() + 'SPARE = "extra.mem"\n')
        self.compile(write_lock=True)
        expected = dict(DATA=digest(self.image), SPARE=digest(spare))
        resources = self.tool("resources")
        self.assertEqual(resources["inputs"]["images"], expected)
        out = self.root / "export"
        args = ("--target", ROOT / "examples/stage10/xumi.toml", "--export-only")
        self.tool("timing", *args, "--out", out)
        report = out / "report.json"
        self.assertEqual(json.loads(report.read_bytes())["images"], expected)
        self.assertEqual(json.loads((out / "design.netmap").read_bytes())["images"],
                         {"DATA": expected["DATA"]})
        spare.write_text("1\n2\n")
        self.tool("resources", error="E_LOCK")
        self.compile(write_lock=True)
        self.tool("timing", *args, "--verify-report", report, error="E_STALE_REPORT")
        self.assertEqual(self.tool("resources")["outputs"], resources["outputs"])

    def test_export_only_does_not_claim_memory_mapping(self):
        self.prepare_ram()
        out = self.root / "export"
        args = ("--target", ROOT / "examples/stage10/xumi.toml", "--export-only")
        self.tool("timing", *args, "--out", out)
        path = out / "report.json"
        report = json.loads(path.read_bytes())
        self.assertEqual(report["status"], "not_run")
        self.assertEqual(report["images"], {"DATA": digest(self.image)})
        self.assertEqual(report["image_files"], {"DATA": "rom.hex"})
        self.image.write_text("2\n0\n")
        self.tool("timing", *args, "--verify-report", path, error="E_STALE_REPORT")

    def test_direct_ir_consumer_rejects_parent_only_binding(self):
        self.manifest.write_text('''version = 1
top = "Top"
source = "Top.xum"
[images]
CODE = "rom.hex"
[dependencies]
leaf = { path = "leaf.toml", version = "1.0.0" }
''')
        (self.root / "Top.xum").write_text('''module Top(in clk: clock, in rst: bit, in addr: uint[2], out q: uint[8]) {
    sync rising(clk) reset high(rst) {
        inst u = Rom(clk=clk, rst=rst, addr=addr)
        drive q=u.q
    }
}
''')
        leaf = self.root / "leaf.toml"
        leaf.write_text(MANIFEST.split("[images]")[0] + '[package]\nname="leaf"\nversion="1.0.0"\n')
        # Direct linking succeeds because the compiler has no package boundaries.
        ir = json.loads(subprocess.check_output(
            [COMPILER, "Top.xum", "--lib", "rom.xum", "--image", "CODE=rom.hex", "--emit", "ir"],
            cwd=self.root))
        bad = self.reject(check_boundaries, "E_IMAGE", resolve(self.manifest), ir)
        self.assertEqual((bad["unit"], bad["primary"]["line"]), ("leaf", 3))
        self.reject(self.compile, "E_IMAGE", write_lock=True)
        leaf.write_text(leaf.read_text() + '[images]\nCODE="rom.hex"\n')
        check_boundaries(resolve(self.manifest), ir)
        built = self.compile(write_lock=True)
        for unit in built.report["units"].values():
            self.assertEqual(unit["images"], {"CODE": "rom.hex"})
