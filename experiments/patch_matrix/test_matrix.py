import unittest

from . import CONFIGS, EXTRA, HERE, LONG, PREVIOUS, coverage, digest, encode, read


class Matrix(unittest.TestCase):
    def setUp(self):
        self.cases = read(HERE / "previous.json.gz")
        self.assertEqual(digest(encode(self.cases)), PREVIOUS)
        self.cases.update(extra=EXTRA, ignored={k: sorted(LONG) for k in CONFIGS},
                          rerun={k: sorted(LONG) for k in CONFIGS})

    def test_same_count_substitution(self):
        coverage(self.cases)
        self.cases["profiles"]["legacy"][-1] = "zzzz_fake"
        with self.assertRaisesRegex(ValueError, "legacy missing tests"):
            coverage(self.cases)

    def test_alias(self):
        self.cases["aliases"].pop("generate")
        with self.assertRaisesRegex(ValueError, "aliases"):
            coverage(self.cases)

    def test_ignored_must_run(self):
        self.cases["rerun"]["combined"].pop()
        with self.assertRaisesRegex(ValueError, "long tests"):
            coverage(self.cases)

    def test_synthesis_must_match(self):
        self.cases["stage5"][0]["cells"] += 1
        with self.assertRaisesRegex(ValueError, "stage5"):
            coverage(self.cases)
