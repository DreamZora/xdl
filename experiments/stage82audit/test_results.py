import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from ..stage74.report import sha
from . import HERE
from .__main__ import collect, expected, read
from .counts import check


class Audit(TestCase):
    def test_replay_counts(self):
        check(read(HERE/"counts.json"))

    def test_combined_run(self):
        data = read(HERE/"summary.json")
        self.assertEqual(data["observations"], read(HERE.parent/"stage82/summary.json")["observations"])
        self.assertEqual(data["physical"], expected())
        self.assertTrue(sha(data["compiler"]) and sha(data["orc"]))
        self.assertNotEqual(data["compiler"], data["orc"])

    def test_wrong_tool_rejected_before_signing_off(self):
        with TemporaryDirectory() as work:
            root = Path(work)
            data = read(HERE/"summary.json")
            (root/"accept").mkdir()
            (root/"accept/summary.json").write_text(json.dumps(data))
            for key in ("t1", "t2", "t3"):
                row = read(HERE.parent/f"stage82{key}/results.json")
                identity = row["identity"] if key == "t2" else row
                identity["compiler"] = data["compiler"]
                (root/key).mkdir()
                (root/key/"results.json").write_text(json.dumps(row))
            self.assertEqual(collect(root, data["compiler"], data["orc"]), data)
            for key in ("t1", "t2", "t3"):
                path = root/key/"results.json"
                original = path.read_bytes()
                row = read(path)
                identity = row["identity"] if key == "t2" else row
                identity["compiler"] = data["orc"]
                path.write_text(json.dumps(row))
                with self.subTest(flow=key), self.assertRaisesRegex(ValueError, "wrong .* compiler"):
                    collect(root, data["compiler"], data["orc"])
                path.write_bytes(original)
