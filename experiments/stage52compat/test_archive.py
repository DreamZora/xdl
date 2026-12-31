"""Verify input coverage against fixed sources without invoking a compiler."""
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from experiments.legacy_release import source as v1_source
from xumi_tools.project import digest
from .__main__ import HERE, INPUTS, MASK_CHANGES
from .names import FORMS, RESERVED, WORDS, prepare


class Coverage(unittest.TestCase):
    def test_mask_snapshots(self):
        self.assertEqual(digest(MASK_CHANGES),
                         "e975fbfdf15f7422e5650a6a355ec77438bb5f9e4199609c9bc11a80f11fe4e3")
        changes = json.loads(MASK_CHANGES.read_bytes())
        sources = {key[7:] for key in changes if key.startswith("source/")}
        outputs = {key[7:] for key in changes if key.startswith("output/")}
        self.assertEqual((len(sources), len(outputs)), (8, 5))
        self.assertEqual(sources-outputs, {"examples/imports/Widen.xdl",
                                         "examples/imports/samples/Channel.xdl",
                                         "examples/imports/samples/detail/Clip.xdl"})
        for old, new in changes.values():
            self.assertNotEqual(old, new)

    def test_archived_inputs(self):
        result = json.loads((HERE / "results.json").read_text())["result"]
        self.assertEqual(result["inputs"], digest(INPUTS))
        self.assertEqual(result["counts"], dict(project=31, sim=9, events=4, source=404, output=403,
                                                 both=1, clocked=6, names=320, reserved=40))
        self.assertEqual(set(result["hashes"]), set(result["counts"]))
        for value in result["hashes"].values():
            self.assertRegex(value, r"^[0-9a-f]{64}$")
        rows = [line.split() for line in INPUTS.read_text().splitlines()]
        self.assertEqual(len({r[0] for r in rows}), len(rows))
        self.assertEqual(Counter(Path(r[0]).suffix for r in rows), {".toml": 31, ".xdl": 410})
        self.assertEqual(sum(r[0].endswith("/clocked.xdl") for r in rows), 6)
        self.assertEqual(sum(r[-1] == "events" for r in rows), 4)
        for row in rows:
            for entry in row:
                if entry != "events":
                    self.assertTrue(v1_source(entry.split("=")[-1]).is_file(), entry)

    def test_identifier_coverage(self):
        self.assertEqual((len(set(WORDS)), len(FORMS)), (16, 20))
        self.assertFalse(set(WORDS) & set(RESERVED))
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for role in FORMS:
                for word in (*WORDS, *RESERVED):
                    req = prepare(root, role, word)
                    top = (root / req["top"]).read_text()
                    self.assertRegex(top, rf"\b{word}\b")
                    self.assertNotIn("NAME", top)
                    for name in (*req.get("libs", []), *req.get("libraries", {}).values()):
                        self.assertNotIn("NAME", (root / name).read_text())
