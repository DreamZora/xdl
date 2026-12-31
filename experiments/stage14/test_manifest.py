import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.project import ProjectError, encoded, resolve

FIXTURE = Path(__file__).parent.resolve()
REPO = FIXTURE.parents[1]


class ProjectCase(unittest.TestCase):
    fixture = FIXTURE / "xumi.toml"

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        project = resolve(self.fixture)
        for unit in project.units().values():
            for path in unit.files():
                dest = self.work / path.relative_to(REPO)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, dest)
        self.path = self.work / self.fixture.relative_to(REPO)
        self.queue = self.work / "examples/fifo2/next.xum"

    def rejects(self, code, function, *args, **kwargs):
        with self.assertRaises(ProjectError) as raised:
            function(*args, **kwargs)
        self.assertEqual(raised.exception.code, code, str(raised.exception))
        return raised.exception


class ManifestTests(ProjectCase):
    def test_relocated_diamond_and_lock(self):
        project = resolve(self.path)
        self.assertEqual(project.lock(), resolve(FIXTURE / "xumi.toml").lock())
        self.assertEqual(list(project.units()), ["grant", "queue", "serial", "@root"])
        self.assertEqual(project.libs.count(self.queue), 1)
        self.assertEqual(project.params, {"DIV": 3})
        self.rejects("E_LOCK", project.verify_lock)
        project.lockfile.write_bytes(encoded(project.lock()))
        project.verify_lock()
        project.source.write_text("broken edit")
        resolve(self.path).verify_lock()
        self.queue.write_text("pending edit")
        error = self.rejects("E_LOCK", resolve(self.path).verify_lock)
        self.assertEqual(error.context["changed"],
                         ["packages", "queue", "sha256", "../../examples/fifo2/next.xum"])
        project.lockfile.write_bytes(b"invalid")
        self.rejects("E_LOCK", resolve(self.path).verify_lock)

    def test_bad_pin_cycle_and_absent_dependency(self):
        serial = self.path.with_name("serial.toml")
        source = serial.read_text()
        serial.write_text("[broken")
        self.assertIn("serial.toml", str(self.rejects("E_MANIFEST", resolve, self.path)))
        serial.write_text(source.replace('queue = {', 'other = {'))
        self.rejects("E_PACKAGE", resolve, self.path)
        serial.write_text(source.replace('queue.toml', 'serial.toml'))
        self.rejects("E_CYCLE", resolve, self.path)
        serial.write_text(source.replace('queue.toml', 'missing.toml'))
        self.rejects("E_INPUT", resolve, self.path)
        serial.write_text(source.replace('version = "1.0.0" }', 'version = "2.0.0" }'))
        self.rejects("E_PACKAGE", resolve, self.path)

    def test_no_scripts_unknown_fields_or_implicit_files(self):
        source = self.path.read_text()
        for field, code in [('run = "ignored"', "E_MANIFEST"), ('libs = "x"', "E_MANIFEST"),
                            ('libs = ["/etc/unused.xum"]', "E_INPUT"),
                            ('libs = ["../../examples/fifo2/next.xum"]', "E_DUPLICATE")]:
            with self.subTest(field=field):
                self.path.write_text(field + "\n" + source)
                self.rejects(code, resolve, self.path)
        self.path.write_text(source.replace("DIV = 3", "DIV = true"))
        self.rejects("E_MANIFEST", resolve, self.path)
        self.path.write_text(source)
        self.queue.rename(self.queue.with_name("Fifo2.xum"))
        self.rejects("E_INPUT", resolve, self.path)

    def test_name_conflict(self):
        serial = self.path.with_name("serial.toml")
        serial.write_text(serial.read_text().replace("queue.toml", "second.toml"))
        shutil.copyfile(serial.with_name("queue.toml"), serial.with_name("second.toml"))
        self.assertIn("duplicate package queue", str(self.rejects("E_PACKAGE", resolve, self.path)))

    def test_existing_manifests(self):
        rig = resolve(REPO / "experiments/hierarchy_probe/rig/xumi.toml")
        self.assertEqual((len(rig.libs), len(rig.timing)), (7, 2))
        target = resolve(REPO / "examples/targets/xumi.toml")
        self.assertEqual(len(target.libs), 1)
        self.assertEqual(set(target.lock()["target"]["selected"]), {"device", "primitive", "toolchain"})
