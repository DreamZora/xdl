"""Offline audit of the archived truth tables, identities and edited sources."""

from hashlib import sha256
import json
import unittest

from . import check


class TypeAudit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads(check.ARCHIVE.read_text())

    def test_archive(self):
        release = json.loads((check.ROOT / "experiments/patch_release/build.json").read_text())
        matrix = json.loads((check.ROOT / "experiments/patch_matrix/results.json").read_text())
        self.assertEqual(self.report["compilers"], dict(published=release["package"]["compiler"],
                                                       default=matrix["hashes"]["default"]))
        for top in ("WordOps", "Fold"):
            points = self.report["points"][top]
            self.assertEqual(len(points), 3)
            for n, point in zip((1, 3, 5), points):
                param, inputs, outputs, rows = check.circuit(top, n)
                self.assertEqual(point["parameters"], {param: n})
                count = 1 << sum(inputs.values())
                self.assertEqual(point["vectors"], count)
                keys = [int(check.bits(row["inputs"], inputs), 2) for row in rows]
                self.assertEqual(keys, list(range(count)))
                table = "\n".join(check.bits(row["inputs"], inputs) + " " +
                                  check.bits(row["expect"], outputs) for row in rows)
                self.assertEqual(sha256(table.encode()).hexdigest(), point["table"])
                self.assertEqual(set(point["outputs"]), set(check.FORMATS))

    def test_edges(self):
        rows = [(w, row["inputs"]["k"], row["expect"]["selected"])
                for w in (1, 3, 5) for row in check.words(w)]
        self.assertEqual(sum(k < w for w, k, _ in rows), 744)
        self.assertEqual(sum(k == w for w, k, _ in rows), 168)
        self.assertEqual(sum(k > w for w, k, _ in rows), 432)
        self.assertFalse(any(value for w, k, value in rows if k >= w))
        cases = {tuple(row["inputs"].values()): row["expect"] for row in check.words(3)}
        both_negative = cases[7, 2, 3]
        self.assertEqual((both_negative["full"], both_negative["signed_full"], both_negative["asr"]), (14, 2, 7))
        negative = cases[7, 1, 2]
        self.assertEqual((negative["signed_full"], negative["above_zero"]), (31, 1))
        self.assertEqual(list(check.folds(1))[-1]["expect"], dict(code=11, last=1, valid=0))
        self.assertEqual(list(check.folds(3))[-1]["expect"], dict(code=13, last=1, valid=0))

    def test_edits(self):
        edits = self.report["edits"]
        self.assertEqual(set(edits), {case[0] for case in check.edits()})
        self.assertEqual({key for key, v in edits.items() if v.get("ok")}, {"skipped", "zero_trip"})
        self.assertEqual(sum("code" in edit for edit in edits.values()), 23)
        for name, top, _, old, new, code, token in check.edits():
            source = (check.HERE / (top + ".xdl")).read_text()
            self.assertIn(old, source)
            if code is None:
                continue
            item = edits[name]
            self.assertEqual((item["code"], item["token"]), (code, token))
            file, line, col = item["at"].split(":")
            self.assertEqual(file, top + ".xdl")
            text = source.replace(old, new, 1).splitlines()[int(line)-1]
            self.assertTrue(text.startswith(token, int(col)-1), name)
