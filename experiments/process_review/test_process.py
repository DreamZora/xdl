"""Supervise passing, failing and interrupted command trees and real EDA programs."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.process import ToolFailure, checked, execute, replay
from xumi_tools.process.vvp import plugins
from . import ERROR, GOOD


@unittest.skipUnless(sys.platform == "linux", "Linux process supervision")
class Review(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.records = self.work / "records"

    def attempt(self, *args, inputs=(), **options):
        return execute(self.work, *args, inputs=inputs, records=self.records, **options)

    def python(self, text, **options):
        return self.attempt(sys.executable, "-c", text, **options)

    def test_distinguish_status(self):
        for program, status, code in [
            ("print('Warning: zero errors')", "ok", 0),
            ("import sys; print('ERROR: probe', file=sys.stderr)", "diagnostic", 0),
            ("raise SystemExit(139)", "exit_error", 139),
            ("import os; os.kill(os.getpid(), 15)", "signal", -signal.SIGTERM),
        ]:
            with self.subTest(program=program):
                attempt = self.python(program)
                self.assertEqual((attempt.status, attempt.report["returncode"]), (status, code))
        self.assertEqual(self.attempt("./missing-executable").status, "launch_error")
        self.assertEqual(self.python("pass", expected_stdout="PASS 3").status, "missing_output")
        short = self.python("print('PASS 2')", expected_stdout="PASS 3")
        self.assertEqual(short.status, "invalid_output")
        self.assertEqual(replay(short.directory).status, "invalid_output")

    @unittest.skipUnless(Path("/usr/bin/time").is_file(), "GNU time")
    def test_wrapper_preserves_signal_evidence(self):
        result = self.attempt("/usr/bin/time", "-f", "%M", "-o", "cost", sys.executable,
                              "-c", "import os; os.kill(os.getpid(), 15)",
                              outputs=["cost"], time_report="cost")
        self.assertEqual((result.status, result.report["signal"]), ("signal", 15))
        self.assertEqual(result.report["returncode"], 143)
        request = json.loads((result.directory / "request.json").read_bytes())
        self.assertEqual(request["executables"].keys(), {"/usr/bin/time", sys.executable})

    def test_output_is_private_and_verified(self):
        old = self.work / "report"
        old.write_bytes(b"old")
        for cmd in ("pass", "open('report', 'w').close()",
                    "import os; os.symlink('../request.json', 'report')"):
            self.assertEqual(self.python(cmd, outputs=["report"]).status, "missing_output")
        with self.assertRaises(ToolFailure) as failure:
            checked(self.work, sys.executable, "-c", "open('report','w').write('new'); print('ERROR: x')",
                    records=self.records, inputs=[], outputs=["report"])
        self.assertEqual(old.read_bytes(), b"old")
        self.assertEqual(failure.exception.attempt.status, "diagnostic")
        self.assertTrue((failure.exception.attempt.directory / "result.json").is_file())
        for name in ("../outside", "/tmp/output", ".", ".."):
            with self.assertRaises(ValueError):
                self.python("pass", outputs=[name])

    def test_timeout_and_exited_driver_leave_no_child(self):
        # The child changes session, so just killing the original process group
        # would leave it running. Both jobs run in parallel to check isolation.
        start = """import os, time
r,w = os.pipe()
if os.fork() == 0:
    os.setsid()
    print(os.getpid(), flush=True)
    os.write(w, b'x')
    time.sleep(60)
    os._exit(0)
os.read(r, 1)
"""
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(self.python, start + tail, timeout=limit)
                    for tail, limit in (("time.sleep(60)", 1), ("", 5))]
            results = [job.result() for job in jobs]
        self.assertEqual([s.status for s in results], ["timeout", "orphan"])
        for attempt in results:
            child = int(attempt.log("stdout"))
            self.assertIn(child, attempt.report["orphan_pids"])
            self.assertFalse(Path(f"/proc/{child}").exists())

    def test_interrupt_stops_group_and_preserves_status(self):
        # Interrupt only a dedicated launcher. A second child remains in the
        # original process group, unlike the detached case above.
        driver = """import os, signal, sys, time
if os.fork() == 0:
    time.sleep(60)
else:
    print(os.getpid(), flush=True)
    os.kill(int(sys.argv[1]), signal.SIGINT)
    time.sleep(60)
"""
        launcher = """import os, signal, sys
from xumi_tools.process import execute
# Non-interactive shells may start background jobs with SIGINT ignored.
signal.signal(signal.SIGINT, signal.default_int_handler)
try:
    execute('.', sys.executable, '-c', sys.argv[1], str(os.getpid()), records=sys.argv[2],
            timeout=5, inputs=[])
except KeyboardInterrupt:
    sys.exit(0)
sys.exit(1)
"""
        subprocess.run([sys.executable, "-c", launcher, driver, self.records], check=True, timeout=15)
        record, = self.records.iterdir()
        report = json.loads((record / "result.json").read_bytes())
        self.assertEqual(report["status"], "cancelled")
        self.assertFalse(Path(f"/proc/{int((record / 'stdout').read_text())}").exists())

    def test_plugin_fingerprints_and_resources(self):
        plugin = self.work / "example.vpi"
        plugin.write_text("fixture")
        program = self.work / "sim"
        program.write_text(f'#! /usr/bin/vvp\n:vpi_module "{plugin}";\n:vpi_module "name";\n'
                           f'code\n:vpi_module "/no/such/plugin";\n')
        self.assertEqual(plugins(program), [plugin])
        attempt = self.python("import time; time.sleep(.25)", runtime_files=plugins(program),
                              sample_resources=True)
        self.assertEqual(attempt.status, "ok")
        data = attempt.report["resources"]
        self.assertGreater(data["samples"], 0)
        self.assertGreater(data["max_stack_map_kib"], 0)
        self.assertGreater(data["peak_rss_kib"], 0)
        self.assertEqual(data["stack_soft_bytes"], [attempt.report["stack_bytes"][0]])
        plugin.write_text("modified")
        with self.assertRaisesRegex(ValueError, "runtime dependency changed"):
            replay(attempt.directory)
        plugin.unlink()
        missing = self.python("print('PASS')", runtime_files=plugins(program))
        self.assertEqual(missing.status, "dependency_error")
        self.assertEqual(missing.report["dependency_errors"], [str(plugin)])
        self.assertIsNone(json.loads((missing.directory / "request.json").read_bytes())
                          ["dependencies"][str(plugin)])

    def test_same_inputs_retry_is_separate(self):
        source = self.work / "value"
        source.write_text("fixture")
        first = self.python("import time; time.sleep(.3); print(open('value').read())",
                            inputs=["value"], timeout=.1, expected_stdout="fixture")
        self.assertEqual(first.status, "timeout")
        source.write_text("edited")
        second = replay(first.directory, timeout=5)
        self.assertEqual(second.status, "ok")
        saved = [json.loads((a.directory / "request.json").read_bytes()) for a in (first, second)]
        self.assertEqual(saved[0]["inputs"], saved[1]["inputs"])
        self.assertEqual(saved[1]["replay_of"], str(first.directory))
        self.assertEqual(json.loads((first.directory / "result.json").read_bytes()), first.report)
        (first.directory / "inputs/value").write_text("damaged")
        with self.assertRaisesRegex(ValueError, "input changed"):
            replay(first.directory)

    @unittest.skipUnless(shutil.which("yosys"), "requires Yosys")
    def test_yosys(self):
        (self.work / "stage.v").write_text("module Top(input a,output y); assign y = a; endmodule")
        script = "read_verilog stage.v; hierarchy -check -top Top; check -assert"
        for post, expected in [("; write_json out.json", "ok"), ("", "missing_output"),
                               ("; no_such_command", "diagnostic")]:
            result = self.attempt("yosys", "-q", "-p", script + post,
                                  inputs=["stage.v"], outputs=["out.json"])
            self.assertEqual(result.status, expected)
            if expected == "ok":
                payload = json.loads((result.directory / "work/out.json").read_bytes())
                self.assertIn("Top", payload["modules"])

    @unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "requires Icarus")
    def test_icarus(self):
        for source, expected in [(GOOD, "ok"), (ERROR, "diagnostic")]:
            (self.work / "tb.v").write_text(source)
            checked(self.work, "iverilog", "-g2012", "-o", "sim", "tb.v", records=self.records,
                    inputs=["tb.v"], outputs=["sim"])
            result = self.attempt("vvp", "sim", inputs=["sim"], expected_stdout="PASS")
            self.assertEqual(result.report["returncode"], 0)
            self.assertEqual(result.status, expected)
            self.assertIn("PASS", result.log("stdout").splitlines())
