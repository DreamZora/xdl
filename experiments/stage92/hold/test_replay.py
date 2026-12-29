"""Keep the disclosed workload separate from the first, blinded observation."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .__main__ import ARCHIVE, CANDIDATE, FORMATS, HERE, git_data
from .replay import CHANGED_CASES, EDITS, REPLAY, REVISION, source_ids, summarize


class RepetitionTests(unittest.TestCase):
    def test_preserved_trial_and_optimized_results(self):
        data = json.loads(REPLAY.read_text())
        first = json.loads(ARCHIVE.read_text())
        self.assertEqual(set(data["hardware"]), CHANGED_CASES)
        self.assertEqual(data["samples"], 10456)
        self.assertEqual(data["replays"], 84)
        self.assertEqual(data["hardware"]["delay"], first["cases"]["delay"]["hardware"])
        for name, formats in data["hardware"].items():
            self.assertEqual(set(formats), set(FORMATS))
            for fmt, now in formats.items():
                then = first["cases"][name]["hardware"][fmt]
                self.assertEqual(then["ff_bits"], now["ff_bits"])
                self.assertEqual(then["generic"] - now["generic"], 0 if name == "delay" else 52)
            first["cases"][name]["hardware"] = formats
        first["tools"] = data["tools"]
        self.assertEqual(summarize(first, data["inputs"]), data)
        first["cases"]["round"]["source"] = "edited"
        with self.assertRaisesRegex(ValueError, "round"):
            summarize(first, data["inputs"])

    def test_revised_source_set_and_wrong_copy(self):
        data = json.loads(REPLAY.read_text())
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            directory = root / "std"
            directory.mkdir()
            for file in (CANDIDATE / "std").iterdir():
                if file.name in EDITS:
                    alternate = HERE.parent / EDITS[file.name] / "optimization" / "std" / file.name
                    text = git_data(REVISION, alternate)
                else:
                    text = file.read_bytes()
                (directory / file.name).write_bytes(text)
            self.assertEqual(source_ids(root), data["inputs"])
            (directory / "XDelay.xdl").write_bytes((CANDIDATE / "std/XDelay.xdl").read_bytes())
            with self.assertRaisesRegex(ValueError, "XDelay"):
                source_ids(root)
