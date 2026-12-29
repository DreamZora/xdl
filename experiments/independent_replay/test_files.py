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
