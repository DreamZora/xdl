"""Trace-format fixtures; the kit jobs also trace the actual installed binaries."""
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

from experiments.iteration.standalone import _record_launch, trace_launches
from experiments.stage136delivery.__main__ import launches

BWRAP = f'301   execve("{shutil.which("bwrap")}", ["bwrap", "--unshare-all"], 0xf00 /* 46 vars */) = 0\n'
XUMI = '305   execve("/xumi", ["/xumi", "--version"], 0xbee /* 0 vars */) = 0\n'
SPLIT = XUMI.replace(") = 0", " <unfinished ...>\n305   <... execve resumed>) = 0")


class TraceTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.trace = Path(tmp.name) / "exec.log"

    def append(self, text, status=0):
        with self.trace.open("ab") as log:
            start = log.tell()
            log.write(text.encode())
        _record_launch(self.trace, start, ("--version",), status)

    def test_count_calls_not_lines(self):
        self.append(BWRAP + XUMI)
        self.append(BWRAP + SPLIT, status=1)
        self.assertEqual(launches(self.trace), 2)
        records = list(map(json.loads, self.trace.with_suffix(".jsonl").read_text().splitlines()))
        self.assertEqual([row["status"] for row in records], [0, 1])
        self.assertEqual("".join(row["raw"] for row in records), self.trace.read_text())
        self.trace.write_text(BWRAP + XUMI)
        with self.assertRaisesRegex(ValueError, "trace mismatch"):
            launches(self.trace)

    def test_raw_archive_without_command_index(self):
        self.trace.write_text(BWRAP + SPLIT + BWRAP + XUMI)
        self.assertEqual(launches(self.trace), 2)

    def test_previous_chain_cannot_cover_missing_call(self):
        self.append(BWRAP + XUMI)
        with self.assertRaisesRegex(ValueError, "empty exec trace"):
            self.append("")
        failure = json.loads(self.trace.with_suffix(".jsonl").read_text().splitlines()[-1])
        self.assertEqual(failure["args"], ["--version"])
        self.assertEqual(failure["raw"], "")
        self.assertIn("empty exec trace", failure["error"])
        with self.assertRaisesRegex(ValueError, "invocation 2"):
            launches(self.trace)

    def test_duplicate_chain_in_one_call(self):
        with self.assertRaisesRegex(ValueError, "found 2"):
            self.append((BWRAP + XUMI) * 2)

    def test_interrupted_command_keeps_partial_trace(self):
        self.append(BWRAP, status=None)
        failure = json.loads(self.trace.with_suffix(".jsonl").read_text())
        self.assertEqual(failure["raw"], BWRAP)
        with self.assertRaisesRegex(ValueError, "timed out"):
            launches(self.trace)

    def test_refuse_partial_unexpected_or_failed_exec(self):
        for raw in (
            "", BWRAP, XUMI + BWRAP, BWRAP + XUMI.rstrip(), BWRAP + XUMI + "\n",
            BWRAP + SPLIT.splitlines(keepends=True)[0], BWRAP + SPLIT.replace("305   <", "306   <"),
            BWRAP + SPLIT.replace("execve resumed", "read resumed"),
            BWRAP + SPLIT.replace("305   <", XUMI + "305   <"),
            BWRAP + XUMI.replace("execve(", "execveat(AT_FDCWD, "),
            BWRAP + XUMI.replace("= 0", "= -1 EACCES (Permission denied)"),
            BWRAP + XUMI.replace('"/xumi", [', '"/bin/sh", ['),
            BWRAP + XUMI + '306   execve("/other", [], NULL) = 0\n',
            BWRAP + XUMI + "305   +++ killed by SIGSEGV +++\n",
        ):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                trace_launches(raw)
