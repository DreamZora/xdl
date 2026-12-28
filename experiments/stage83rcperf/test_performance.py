from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..stage79a.__main__ import measured
from ..stage82cpu.report import collect
from .manifest import ROOT, check_history, read, reference
from .report import check_session, edge, judge, memory


class Performance(unittest.TestCase):
    def test_frozen(self):
        self.assertIn("stage79d/summary.json", check_history())
        expected = reference()
        folder = ROOT/"stage82cpu/shared"
        self.assertEqual(read(folder/"summary.json"), collect(folder, expected=expected))
        expected["binaries"].reverse()
        with self.assertRaises(ValueError):
            collect(folder, expected=expected)

    def test_edge_reference(self):
        record = read(ROOT/"stage79c/edge/results.json.gz")
        expected = dict(binaries=record["programs"])
        edge(record, expected)
        record["cases"]["map/duplicate"]["result"][2] += " "
        with self.assertRaises(ValueError):
            edge(record, expected)

    def test_session(self):
        sample = read(ROOT/"stage79d/events/1.json.gz")["events"][0]["values"]["A"]["session"]
        check_session(sample, sample)
        for k in ("initial_ns", "checked_ns", "reply", "checksum"):
            with self.subTest(field=k), self.assertRaises(ValueError):
                check_session(dict(sample, **{k: 1}), sample)

    def test_guard(self):
        win = dict(direction="faster", tail=False)
        pair = [[deepcopy(win) for _ in "12"] for _ in ("wall", "cpu")]
        self.assertEqual(judge(pair), "faster")
        self.assertEqual(judge(pair, True), "peak-risk")
        pair[0][0]["direction"] = "uncertain"
        self.assertEqual(judge(pair), "uncertain")
        pair[1][0]["tail"] = pair[1][1]["tail"] = True
        self.assertEqual(judge(pair), "tail-risk")
        self.assertTrue(memory(dict(A=100, R=100, B=111))["review"])
        self.assertFalse(memory(dict(A=100, R=100, B=110))["review"])
        with self.assertRaises(ValueError):
            memory(dict(A=10, B=10))

    def test_error_channel(self):
        with TemporaryDirectory() as tmp:
            command = ["/bin/sh", "-c", "printf err >&2; exit 1"]
            stamp = sha256(b"err").hexdigest()
            self.assertEqual(measured(Path(tmp), command, error_sha256=stamp)[1], b"")
            for script in ("exit 1", "printf err >&2", "printf x; printf err >&2; exit 1"):
                with self.subTest(script=script), self.assertRaises(ValueError):
                    measured(Path(tmp), [*command[:2], script], error_sha256=stamp)
            with self.assertRaises(ValueError):
                measured(Path(tmp), command)
