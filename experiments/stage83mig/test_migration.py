"""Offline checks of the single allowed library change and stale dependency defense."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from xdl_tools.project import ProjectError
from . import MASK, library_delta, old_and_new
from .migration import stale


class Migration(unittest.TestCase):
    def test_only_masked_merge(self):
        from xdl_tools.project import digest
        from . import ROOT
        key = MASK.removeprefix("stdlib/")
        a, b = old_and_new()
        old = {key: a, "std/bits.xdl": digest(ROOT / "stdlib/std/bits.xdl")}
        new = old | {key: b}
        self.assertEqual(library_delta(old, new), dict(files=2, before=a, after=b))
        for other in (old, {key: b}, new | {"std/bits.xdl": a}, new | {"another": b}):
            with self.assertRaises(ValueError):
                library_delta(old, other)

    def test_either_build_must_refuse_without_writing(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / MASK).parent.mkdir(parents=True)
            (root / MASK).write_bytes(b"before")
            lock = root / "xdl.lock"
            lock.write_bytes(b"locked")
            rejected = ProjectError("E_LOCK", "stale", changed=["imports", MASK, "sha256"])
            with patch("experiments.stage83mig.migration.build", side_effect=[rejected, None]):
                with self.assertRaisesRegex(ValueError, "accepted"):
                    stale(root, "exe", b"after", "cache")

            def changed(*args, **kwargs):
                lock.write_bytes(b"silently changed")
                raise rejected

            with patch("experiments.stage83mig.migration.build", side_effect=changed):
                with self.assertRaisesRegex(ValueError, "mutation"):
                    stale(root, "exe", b"after", "cache")
            self.assertEqual((root / MASK).read_bytes(), b"before")
