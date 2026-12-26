"""Stage 7d.4 keeps the 7d stream, including a real before at the second reset."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .cases import workloads
from .engine_cases import CASES, lengths, series


class EngineCases(unittest.TestCase):
    def test_nested_input_and_continuous_reset(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            for case in workloads() + workloads("extended"):
                with self.subTest(case=case.name):
                    size, frozen = CASES[case.name]
                    previous = b""
                    lengths_seen = []
                    for n, sha, want in series(case, work):
                        lengths_seen.append(n)
                        checked = (work / "checked.jsonl").read_bytes()
                        self.assertEqual(sha, sha256(checked).hexdigest())
                        self.assertTrue(checked.startswith(previous))
                        self.assertGreater(len(checked), len(previous))
                        previous = checked
                        self.assertEqual(checked.count(b"\n"), n)
                        self.assertEqual(want["interpreter"].replace(b'"interpreter"', b'"orc"'),
                                         want["orc"])
                        if n == size:
                            self.assertEqual(sha, frozen)
                    self.assertEqual(tuple(lengths_seen), lengths(case))
                    rows = want["orc"].splitlines()
                    self.assertEqual(len(rows), 2*size+1)
                    old, reset = map(json.loads, rows[size-1:size+1])
                    self.assertEqual(reset["sample"], size+1)
                    self.assertEqual(reset["after"], json.loads(rows[0])["after"])
                    if case.name == "fifo2":
                        self.assertEqual(old["after"]["ready_in"], 1)
                        self.assertEqual(reset["before"], dict(data_out=168, ready_in=0, valid_out=1))
                    elif "rst" in case.inputs:
                        self.assertEqual(reset["before"], old["after"])
                    else:
                        self.assertIsNone(reset["before"])

    def test_four_contiguous_copies_agree_at_all_fifo_resets(self):
        case = workloads()[2]
        self.assertEqual(case.name, "fifo2")
        size = CASES["fifo2"][0]
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            extended = series(case, work, extended=True)
            n, _, first = next(extended)
            self.assertEqual(n, 2*size)
            n, _, second = next(extended)
            self.assertEqual(n, 4*size)
            rows = second["orc"].splitlines()
            self.assertEqual(rows[:2*size], first["orc"].splitlines()[:-1])
            for i in (size, 2*size, 3*size):
                reset = json.loads(rows[i])
                self.assertEqual(reset["sample"], i+1)
                self.assertEqual(reset["before"], dict(data_out=168, ready_in=0, valid_out=1))
                self.assertEqual(reset["after"], json.loads(rows[0])["after"])
