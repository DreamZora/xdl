"""Keep failure diagnostics and the explicit target invocation separate."""
from pathlib import Path
import signal
from subprocess import CompletedProcess
import unittest

from xdl_tools.mapping.__main__ import check_synthesis
from xdl_tools.extensions import resolve


class Task(unittest.TestCase):
    def test_completed_process(self):
        for code, stderr, message in [
            (-signal.SIGSEGV, b"", "SIGSEGV"),
            (3, b"profile rejected\n", "exit 3.*profile rejected"),
            (-999, b"", "signal 999"),
        ]:
            with self.subTest(code=code), self.assertRaisesRegex(ValueError, message):
                check_synthesis(CompletedProcess(["yosys"], code, stderr=stderr))
        check_synthesis(CompletedProcess(["yosys"], 0, stderr=b""))

    def test_task(self):
        root = Path(__file__).resolve().parents[2]
        pkg = root / "extensions/ice40/product"
        record = resolve([pkg], base=root).lock()["packages"]["ice40.product"]
        self.assertEqual(record["version"], "1.1.0")
        self.assertIn("map_external.py", record["files"])
        self.assertIn("map_product.py", record["files"])
