"""Project and LSP should agree across two private roots and a package-owned ROM."""
import shutil

from xumi_tools.project import ProjectError, build
from ..editor.test_server import COMPILER, LspClient, span
from ..stage86projects import IMAGE, WORKSPACE


class Capture(LspClient):
    def setUp(self):
        super().setUp()
        shutil.copytree(WORKSPACE, self.root, dirs_exist_ok=True)
        self.manifest = self.root / "xumi.toml"
        self.top = self.root / "Capture.xum"
        self.events = self.root / "events/Events.xum"

    def compare(self, path, edited, code, where):
        original = path.read_text()
        lock = self.root / "xumi.lock"
        before = lock.read_bytes()
        baseline = build(self.manifest, COMPILER, locked=True)
        self.assertEqual(baseline.report["libraries"], {
            "signal.level": "measure/lib/signal/level.xum", "stream.slot": "events/lib/stream/slot.xum",
        })
        # Ask the project tool to validate the candidate independently of the editor.
        path.write_text(edited)
        with self.assertRaises(ProjectError) as caught:
            build(self.manifest, COMPILER, write_lock=True)
        self.assertEqual(caught.exception.code, code)
        self.assertEqual(lock.read_bytes(), before)
        path.write_text(original)

        self.start("--project", self.manifest)
        top, uri = self.top.as_uri(), path.as_uri()
        self.open(top, self.top.read_text())
        self.assertEqual(self.diagnostics(top, 1), [])
        self.open(uri, edited)
        self.assertEqual(self.diagnostics(top, 1), [])
        issue, = self.diagnostics(uri, 1)
        self.assertEqual((issue["code"], issue["range"]), (code, where))
        self.close(uri)
        self.assertEqual(self.diagnostics(uri), [])
        self.assertEqual(self.diagnostics(top, 1), [])
        self.shutdown()
        self.assertEqual((path.read_text(), lock.read_bytes()), (original, before))
        self.assertEqual(build(self.manifest, COMPILER, locked=True).artifacts, baseline.artifacts)
        return issue

    def test_bad_private_image_and_close(self):
        image = self.root / IMAGE
        issue = self.compare(image, image.read_text().replace("20", "zz"), "E_IMAGE", span(1, 0, 2))
        self.assertEqual(issue["data"]["instance"], "Capture.filter")
        related, = issue["relatedInformation"]
        self.assertEqual(related["location"], dict(uri=(self.root / "measure/Measure.xum").as_uri(),
                                                   range=span(7, 41, 47)))

    def test_cannot_borrow_sibling_directory(self):
        edited = "import signal.level as Hidden\n" + self.events.read_text()
        issue = self.compare(self.events, edited, "E_IMPORT", span(0, 7, 19))
        self.assertIn("events/xumi.toml", issue["message"])

    def test_cannot_borrow_sibling_image(self):
        # The linked program has LIMITS. Only an independent package check catches this.
        rom = ("        rom checkTable: uint[8] depth 4 init LIMITS\n"
               "        port query = read_now(checkTable, slice(data_in, 1, 0))\n")
        edited = self.events.read_text().replace("        inst buf", rom + "        inst buf")
        issue = self.compare(self.events, edited, "E_IMAGE", span(8, 45, 51))
        self.assertIn("events/xumi.toml", issue["message"])
