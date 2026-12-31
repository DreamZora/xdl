"""Recheck enrollment, independent vectors, draft fingerprints and timelines."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import HERE, TASKS, json, material, prepare, sha256, vectors
from .__main__ import changes


class Pairs(unittest.TestCase):
    def test_records(self):
        records = json.loads((HERE/"results.json").read_bytes())
        sessions = json.loads((HERE/"answers/session.json").read_bytes())
        self.assertEqual(tuple(records), TASKS)
        self.assertEqual(tuple(sessions), TASKS)
        for task, item in records.items():
            session = sessions[task]
            self.assertEqual(session["other_edits"], 0)
            self.assertLess(session["elapsed_ms"], 300000)
            self.assertEqual((session["end_ns"]-session["start_ns"])//1000000, session["elapsed_ms"])
            self.assertGreater(session["elapsed_ms"], 0)
            draft = HERE/"answers"/task/Path(next(iter(material(task)))).with_suffix(".xdl")
            self.assertEqual(sha256(draft.read_bytes()).hexdigest(), item["first_sha256"])
            self.assertEqual(changes(task, draft.read_text()), item["changes"])
            self.assertTrue(item["passed"])
            self.assertEqual(len(item["tested"]), 4)
            for width, check in item["tested"].items():
                payload = "".join(json.dumps(row)+"\n" for row in vectors(task, int(width)))
                self.assertEqual(check["vectors"], sha256(payload.encode()).hexdigest())
                self.assertTrue(check["passed"])
                self.assertEqual(check["diagnostic"], "")
        for a, b in ((TASKS[0], TASKS[3]), (TASKS[1], TASKS[2])):
            self.assertEqual(records[a]["tested"], records[b]["tested"])
            self.assertEqual(sessions[a]["compiler_sha256"], sessions[b]["compiler_sha256"])

    def test_blind_package(self):
        with TemporaryDirectory() as d:
            for task in TASKS:
                folder = Path(d)/task
                prepare(task, folder)
                self.assertEqual({p.name for p in folder.iterdir()}, {"task.txt", *material(task)})
                with self.assertRaises(FileExistsError):
                    prepare(task, folder)

    def test_coverage(self):
        rows = list(vectors("width-old", 8))
        self.assertTrue(any(r["inputs"]["fast"] and r["inputs"]["advance"]
                            and not r["inputs"]["load"] and r["before"]["q"] > r["expect"]["q"]
                            for r in rows[1:]))
        self.assertTrue(any(r["inputs"]["load"] and r["inputs"]["advance"]
                            and r["expect"]["q"] == r["inputs"]["data_in"] for r in rows))
        chain = list(vectors("queue-old", 8))
        self.assertTrue(any(not r["expect"]["ready_in"] for r in chain))
        self.assertTrue(any(r["inputs"]["rst"] and r["before"]["valid_out"] for r in chain[1:]))
        self.assertFalse(chain[-1]["expect"]["valid_out"])
