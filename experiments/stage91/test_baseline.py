"""Bind the archived v1.0.1 results to the original examples and oracles."""

from collections import Counter
from hashlib import sha256
import json
import unittest

from . import baseline as b


class BaselineTests(unittest.TestCase):
    def test_candidates(self):
        data = json.loads(b.ARCHIVE.read_text())
        release = json.loads((b.ROOT / "experiments/patch_release/build.json").read_text())
        self.assertEqual(data["builds"], [release["package"]["compiler"],
                                          release["python"]["default"]["compiler"]])
        self.assertEqual(set(data["syntax"]), {n for n, p, _ in b.cases() if not p})
        self.assertEqual(len(data["syntax"]), 14)
        codes = Counter()
        for name, variants in data["syntax"].items():
            self.assertEqual(set(variants), set(b.VARIANTS))
            for variant, result in variants.items():
                path = b.ORIGINAL / "examples" / name / f"{variant}.xdl"
                self.assertEqual(result["source"], sha256(path.read_bytes()).hexdigest())
                if variant == "next":
                    self.assertRegex(result["ir"], r"^[0-9a-f]{64}$")
                else:
                    codes[variant, result["rejection"].split()[-1]] += 1
        self.assertEqual(codes, {("clocked", "E_SYNTAX"): 8, ("clocked", "E_CONST"): 6,
                                 ("step", "E_SYNTAX"): 14})

    def test_corpus(self):
        replay = json.loads(b.ARCHIVE.read_text())["replay"]
        expected = list(b.cases())
        self.assertEqual(len(replay), len(expected))
        self.assertEqual(len(replay), 36)
        for row, (name, params, vectors) in zip(replay, expected):
            samples = "".join(json.dumps(r, sort_keys=True) + "\n" for r in b.stimulus(vectors))
            self.assertEqual(row, dict(circuit=name, params=params, after=len(vectors),
                                       before=sum(len(v) == 3 for v in vectors[1:]),
                                       stimulus=sha256(samples.encode()).hexdigest()))
        self.assertEqual(sum(r["after"] for r in replay), 3746)
        self.assertEqual(sum(r["before"] for r in replay), 1146)
