"""V1 child failures must never clear an error using an earlier answer."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest

from xumi_tools.editor.diagnostics import Workspace
from xumi_tools.editor.session import CompilerSession
from xumi_tools.editor.text import Document

from ..editor import COMPILER
from ..editor.test_server import LspClient


@unittest.skipUnless(os.name == "posix", "nonblocking POSIX pipes")
class Transport(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.program = self.root / "stub"
        self.session = CompilerSession(self.program, "persistent", timeout=3)
        self.addCleanup(self.session.close)

    def stub(self, script):
        self.program.write_text(f"#!{sys.executable}\nimport json, sys, time\n" + script)
        self.program.chmod(0o700)

    def check(self):
        path = self.root / "Top.xum"
        doc = Document(path.as_uri(), 1, "module Top(in x: bit, out y: bit) { drive y = x }")
        workspace = Workspace(None, {path: doc})
        return workspace.check(self.session, path, workspace.groups()[path])

    def test_bad_response_drops_session_and_next_check_recovers(self):
        for value in (b"", b"{", b"{}\n", b"invalid\n", b"{}\n{}\n",
                      b'{"version":1,"ok":1}\n', b'{"version":1,"ok":true}\n'):
            with self.subTest(value=value):
                self.stub("input()\nsys.stdout.buffer.write(" + repr(value) + ")\n")
                self.assertEqual(self.check()[1]["code"], "E_EDITOR_CHECK")
                self.assertIsNone(self.session._child)
                self.stub(f"import os\nos.execv({str(COMPILER)!r}, sys.argv)\n")
                self.assertIsNone(self.check())
                self.session.close()

    def test_bad_navigation_artifacts_are_not_reused(self):
        from xumi_tools.editor.navigation import Index
        from xumi_tools.editor.server import Server

        server = Server(self.program, compiler_session="persistent")
        self.addCleanup(server.session.close)
        source = self.root / "Top.xum"
        docs = {source: Document(source.as_uri(), 1, "module Top(in x: bit, out y: bit) { drive y = x }")}
        for bad in (dict(ir=None, sources=None),
                    dict(ir={"format": "xumi-ir-v1"}, sources={"format": "xumi-sources-v1", "files": []})):
            with self.subTest(bad=bad):
                self.stub(f"""input()
print(json.dumps(dict(version=1, ok=True, top='Top', artifacts={bad!r})), flush=True)
time.sleep(30)
""")
                with self.assertRaisesRegex(ValueError, "E_EDITOR_CHECK"):
                    Index(server, source, docs)
                self.assertIsNone(server.session._child)
                self.stub(f"import os\nos.execv({str(COMPILER)!r}, sys.argv)\n")
                self.assertIn(source, Index(server, source, docs).files)
                server.session.close()

    def test_process_killed_between_edits(self):
        self.session = CompilerSession(COMPILER, "persistent")
        self.addCleanup(self.session.close)
        self.assertIsNone(self.check())
        child = self.session._child
        child.kill()
        child.wait(timeout=5)
        self.assertEqual(self.check()[1]["code"], "E_EDITOR_CHECK")
        self.assertIsNone(self.session._child)
        self.assertIsNone(self.check())
        self.assertNotEqual(self.session._child.pid, child.pid)
        self.assertTrue(child.stdout.closed and child.stdin.closed)

    def test_timeout_while_reading_and_while_writing(self):
        for script, size in (("input()\ntime.sleep(30)", 1),
                             ("time.sleep(30)", 2**21)):
            with self.subTest(script=script):
                self.stub(script)
                self.session.timeout = 0.2
                path = self.root / "Top.xum"
                doc = Document(path.as_uri(), 1, 'import Vendor from "v.xum"\n//' + "a" * size)
                workspace = Workspace(None, {path: doc})
                issue = workspace.check(self.session, path, workspace.groups()[path])
                self.assertEqual(issue[1]["code"], "E_EDITOR_CHECK")
                self.assertIn("timed out", issue[1]["message"])
                self.assertIsNone(self.session._child)

    def test_long_bidirectional_requests_preserve_line_boundaries(self):
        self.stub("""for line in sys.stdin:
    print(json.dumps(dict(ok=True, version=1, data=json.loads(line)['data'])), flush=True)
""")
        for value in ("x" * 500000, "😀\n" * 40000, "last"):
            result = self.session.run(self.root, dict(data=value))
            self.assertEqual(result["data"], value)


@unittest.skipUnless(os.name == "posix", "POSIX process lifetime")
class Lifetime(LspClient):
    def test_only_requested_checks_share_a_process_and_shutdown_reaps_it(self):
        import shutil
        from ..stage86projects import WORKSPACE

        shutil.copytree(WORKSPACE, self.root, dirs_exist_ok=True)
        top = self.root / "Capture.xum"
        log = self.root / "children"
        wrapper = self.root / "compiler"
        wrapper.write_text(f"""#!{sys.executable}
import os, sys
with open({str(log)!r}, 'a') as stream:
    print(os.getpid(), file=stream)
os.execv({str(COMPILER)!r}, sys.argv)
""")
        wrapper.chmod(0o700)
        for mode, count in (("process", 10), ("snapshot", 2), ("persistent", 1)):
            with self.subTest(mode=mode):
                log.write_text("")
                self.start("--project", self.root / "xumi.toml", "--compiler-session", mode,
                           compiler=wrapper)
                self.open(top.as_uri(), top.read_text())
                self.assertEqual(self.diagnostics(top.as_uri(), 1), [])
                self.change(top.as_uri(), 2, dict(text="// unsaved\n" + top.read_text()))
                self.assertEqual(self.diagnostics(top.as_uri(), 2), [])
                self.shutdown()
                self.stop()
                pids = list(map(int, log.read_text().splitlines()))
                self.assertEqual(len(pids), count)
                for pid in pids:
                    with self.assertRaises(ProcessLookupError):
                        os.kill(pid, 0)
