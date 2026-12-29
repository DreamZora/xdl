"""Offline reference checks. Hardware and diagnostics are replayed by the CLI."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from experiments.stage6a.oracle import vectors_text
from experiments.stage78lang.replay import digest, fingerprint

from .. import ADOPTED, snapshot
from . import CANDIDATE, HERE, nearest, uart_rows
from .__main__ import PROJECTS, inputs, validate
from .precision import POINTS, common, expected, losses, words
from .projects import setup


class Rounding(unittest.TestCase):
    def test_carry_ties_and_limits(self):
        for signed, result, lost, limited, clipped in (
            (-512, -64, 0, -64, 0), (-20, -2, 1, -2, 0), (-12, -2, 1, -2, 0),
            (-4, 0, 1, 0, 0), (-3, 0, 1, 0, 0), (4, 0, 1, 0, 0), (5, 1, 1, 1, 0),
            (12, 2, 1, 2, 0), (20, 2, 1, 2, 0), (507, 63, 1, 63, 0),
            (508, 64, 1, 63, 1), (511, 64, 1, 63, 1),
        ):
            self.assertEqual(nearest(signed, 3), (result, lost))
            self.assertEqual(expected(signed % 1024, 10, 3, 7),
                             f"{result % 256:08b}{lost}{limited % 128:07b}{clipped}")
        self.assertEqual(expected(0, 2, 1, 1), "00000")
        self.assertEqual(expected(2, 2, 1, 1), "11010")

    def test_partial_inputs_are_not_wildcards(self):
        self.assertEqual(common("0x", 1, 1), "00x00")
        self.assertEqual(common("x1", 1, 1), "00100")
        for word, ideal, got in (("0", "0", "x"), ("x", "0", "1"), ("x", "x", "1")):
            with self.assertRaises(ValueError):
                losses([word], [ideal], [got], {"bit": 1})
        self.assertEqual(losses(["x"], ["0"], ["x"], {"bit": 1})["missing"], {"bit": 1})

    def test_serial_liveness(self):
        rows = list(uart_rows())
        self.assertEqual(len(rows), 4100)
        self.assertEqual(sum(i["rst"] for i, _, _ in rows), 3)
        self.assertEqual({a["interval"] for _, a, _ in rows}, {1, 2, 3, 4, 5, 63, 64})
        held = accepted = 0
        for j, (i, _, b) in enumerate(rows):
            if not i["rst"] and i["valid_in"]:
                if b["ready_in"]:
                    accepted += 1
                else:
                    held += 1
                    nxt = rows[j+1][0]
                    self.assertEqual((nxt["valid_in"], nxt["data_in"]), (1, i["data_in"]))
        self.assertEqual((held, accepted), (3193, 35))
        self.assertEqual(rows[-1][1]["tx"], 1)

    def test_archive(self):
        archive = json.loads((HERE / "results.json").read_bytes())
        validate(archive)
        self.assertEqual(archive["files"], inputs(CANDIDATE))
        with TemporaryDirectory() as directory:
            released = Path(directory)
            snapshot(released, ADOPTED, "stdlib")
            self.assertEqual(archive["files"], inputs(released))
        for (w, f, n), row in zip(POINTS, archive["precision"], strict=True):
            samples = words(w, f, n)
            self.assertEqual(row["inputs"], fingerprint(samples))
            self.assertEqual(row["expected"], fingerprint([common(s, f, n) for s in samples]))
            self.assertEqual(row["count"], len(samples))
            self.assertEqual(row["known"], sum("x" not in s for s in samples))
        for name, arms in PROJECTS.items():
            for arm in arms:
                with TemporaryDirectory() as directory:
                    work = Path(directory)
                    case = setup(work, name, arm)
                    row = archive["projects"][name][arm]
                    self.assertEqual(row["files"], {p.name: digest(p) for p in work.glob("*.xdl")})
                    (work / "vectors").write_text(vectors_text(case))
                    self.assertEqual(row["vectors"], digest(work / "vectors"))


if __name__ == "__main__":
    unittest.main()
