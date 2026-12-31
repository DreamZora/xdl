"""Offline checks of the single allowed library change and stale dependency defense."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from experiments.legacy_release import ROOT as V1
from xumi_tools.project import ProjectError, digest
from . import HERE, MASK, library_delta, old_and_new, read
from .audit import cross
from .library import rows, stored_reference
from .migration import stale
from .recover import FAILURE, retain


class Migration(unittest.TestCase):
    def test_changed_index_preserves_other_sources(self):
        report = read(HERE.parent / "stage75/results.json")
        prior = report["stored"]["minimum"]["legacy"]["sources"]
        current = stored_reference(report)["minimum"]["legacy"]["sources"]
        self.assertNotEqual(prior, current)
        report["stored"]["minimum"]["legacy"]["sources"] = current
        with self.assertRaisesRegex(ValueError, "legacy XStored"):
            stored_reference(report)

    def test_original_cross_checks(self):
        report = read(HERE.parent / "stage78/summary.json")
        self.assertEqual(cross(report), report)

    def test_recovery_refuses_other_failures_and_competing_success(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = root / "stage46h.log"
            log.write_text("RuntimeError: unexpected result\n")
            with self.assertRaisesRegex(ValueError, "timeout"):
                retain(root, root / "serial.json", {})
            log.write_text(FAILURE + "\n")
            (root / "stage46h.json").write_text("{}\n")
            with self.assertRaisesRegex(ValueError, "timeout"):
                retain(root, root / "serial.json", {})

    def test_only_masked_merge(self):
        key = MASK.removeprefix("stdlib/")
        a, b = old_and_new()
        old = {key: a, "std/bits.xdl": digest(V1 / "stdlib/std/bits.xdl")}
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

    def test_values_at_boundaries(self):
        for width in (8, 16):
            high = 1 << (width - 1)
            samples = {row["inputs"]["data_in"]: row["expect"] for row in rows(width)
                       if row["inputs"]["data_in"] in (high - 1, high)}
            self.assertEqual(samples[high - 1], dict(zero_ext=high - 1, sign_ext=high - 1))
            self.assertEqual(samples[high], dict(zero_ext=high, sign_ext=15 * high))
        for width in (9, 13):
            samples = list(rows(width))
            for i, saturated, clipped in ((-129, 128, 1), (-128, 128, 0), (127, 127, 0), (128, 127, 1)):
                self.assertEqual(samples[i]["expect"], dict(low_bits=i % 256, saturated=saturated, clipped=clipped))
