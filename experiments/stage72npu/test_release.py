"""Offline checks of candidate binding and failure cases, with no production run claimed."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import HERE, check_board, check_extra, load, pins
from .__main__ import candidate
from .native import checked_trace


class Release(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.binary = "a"*64
        cls.board = load(HERE.parent/"n4b/results.json")
        cls.board["tools"]["xdl_sha256"] = cls.binary
        # Precisely one intentional difference from the archived baseline.
        for sample in cls.board["projects"].values():
            sample["orc"] = "not_run"
        cls.recovery = load(HERE.parent/"n4b/recovery.json")
        cls.recovery["compiler_sha256"] = cls.binary
        cls.cache = load(HERE.parent/"n4b/cache/results.json")
        cls.cache["compiler"] = cls.binary

    def test_identity(self):
        with TemporaryDirectory() as d:
            path = Path(d)/"xdl"
            path.write_bytes(b"example")
            with self.assertRaisesRegex(ValueError, "digest"):
                candidate(path, self.binary, False)
        with self.assertRaisesRegex(ValueError, "compiler"):
            check_board(self.board, "b"*64)
        with self.assertRaisesRegex(ValueError, "compiler"):
            check_extra(self.cache, dict(self.recovery, compiler_sha256="x"), self.binary)

    def test_inputs_and_baseline(self):
        self.assertIn("n5/results.json", pins())
        projects = check_board(self.board, self.binary)
        self.assertEqual(sum(v["samples"]+v["scan"] for v in projects.values()), 37329)
        self.assertEqual(sum(v["phases"] for v in projects.values()), 74654)
        self.assertEqual(sum(v["dma_wins"] for v in projects.values()), 5)
        self.assertEqual(sum(v["cpu_wins"] for v in projects.values()), 92)
        self.assertTrue(all(v["guards"] == 2334 for v in projects.values()))
        check_extra(self.cache, self.recovery, self.binary)

    def test_incomplete_or_hidden_fault(self):
        wrong = deepcopy(self.board)
        del wrong["projects"]["irq_retry"]
        with self.assertRaisesRegex(ValueError, "profile"):
            check_board(wrong, self.binary)
        wrong = deepcopy(self.board)
        del wrong["projects"]["poll_retry"]["source_faults"]["early_done"]
        with self.assertRaisesRegex(ValueError, "source_faults"):
            check_board(wrong, self.binary)
        wrong = deepcopy(self.board)
        command = wrong["projects"]["poll_retry"]["memory"]["commands"][0]
        command["response"] = command["last_write"]
        with self.assertRaisesRegex(ValueError, "response"):
            check_board(wrong, self.binary)

    def test_stale_and_reset_failures(self):
        wrong = deepcopy(self.cache)
        wrong["cases"]["stale-dma/poll"]["first_stale"]["sample"] += 1
        with self.assertRaisesRegex(ValueError, "first_stale"):
            check_extra(wrong, self.recovery, self.binary)
        wrong = deepcopy(self.recovery)
        wrong["stages"]["write"]["physical_dma_writes"] += 1
        with self.assertRaisesRegex(ValueError, "physical_dma_writes"):
            check_extra(self.cache, wrong, self.binary)

    def test_short_and_full_are_distinct(self):
        record = deepcopy(self.board)
        sample = record["projects"]["poll"]
        sample["observation_faults"] = {}
        short = dict(record, projects={"poll": sample}, rebuilt=False)
        check_board(short, self.binary, quick=True)
        with self.assertRaises(ValueError):
            check_board(short, self.binary)
        with self.assertRaises(ValueError):
            check_board(self.board, self.binary, quick=True)

    def test_partial_batch(self):
        trace = [dict(sample=1, after={"done": 0}, before=None),
                 dict(samples=1, checked=1, engine="interpreter", status="ok")]
        expected = [{"expect": {"done": 0}}]
        checked_trace(trace, expected)
        with self.assertRaisesRegex(ValueError, "trace size"):
            checked_trace(trace[1:], expected)
        with self.assertRaisesRegex(ValueError, "difference"):
            checked_trace(trace, [{"expect": {"done": 1}}])
