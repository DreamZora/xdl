from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from .__main__ import copies


class Copies(TestCase):
    def test_paths_and_files_are_independent_even_for_the_same_program(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = root / "original"
            base.write_bytes(b"immutable")
            tools = copies(root, base, base, root / "unused")
            measured = [tools[k] for k in ["base", "repeat", "fast"]]
            self.assertEqual(len({len(bytes(p)) for p in measured}), 1)
            self.assertEqual(len({p.stat().st_ino for p in [base, *measured]}), 4)
            for path in measured:
                self.assertEqual(path.read_bytes(), base.read_bytes())
                self.assertEqual(path.stat().st_mode & 0o777, 0o755)
            with self.assertRaises(FileExistsError):
                copies(root, base, base, root / "unused")


class Replicate(TestCase):
    def test_no_omission_or_control_in_the_three_blocks(self):
        from .report import aggregate
        with self.assertRaisesRegex(ValueError, "three independent"):
            aggregate([{}, {}], [[], []])
        with self.assertRaisesRegex(ValueError, "three independent"):
            aggregate([{}, {}, {}, {}], [[], [], [], []])

    def test_tail_at_rank_291_with_strict_cutoff(self):
        from ..stage87decode.report import distribution
        from ..stage87mixed.report import guard
        arr = [999] * 15 + [105] + [80] * 290
        self.assertEqual(distribution(arr)["p95"], 105)
        self.assertFalse(guard(dict(base=98, repeat=100, fast=105))["risk"])
        arr[15] += 1
        self.assertEqual(distribution(arr)["p95"], 106)
        self.assertTrue(guard(dict(base=98, repeat=100, fast=106))["risk"])


class PipeTranscript(TestCase):
    def test_reply_boundaries_and_input_identity(self):
        from .writes import HERE, audit
        import json
        original = (HERE / "writes.json").read_bytes()
        row = json.loads(original)
        audit(row)
        case = row["cases"]["pipe"]
        count, = case["release"]["cold"]
        case["release"]["cold"] = [count-1, 1]
        with self.assertRaisesRegex(ValueError, "framing"):
            audit(row)
        del row["cases"]["pipe"]
        with self.assertRaisesRegex(ValueError, "programs"):
            audit(row)
