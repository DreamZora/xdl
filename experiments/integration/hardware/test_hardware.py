"""Catch stale replay data, missing hardware paths and false acceptance of bad maps."""
from copy import deepcopy
import unittest

from ...stage82delivery import read
from ...stage88equivd.review import RESULT as OLD
from . import RESULT
from .__main__ import review


class DevelopmentHardware(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = read(RESULT)

    def test_combined(self):
        self.assertEqual(set(review(self.data)), {"n4b", "r6c", "r8"})

    def test_previously_passing_results_do_not_count(self):
        old = read(OLD)
        for name in ("n4b", "r6c", "r8"):
            data = deepcopy(self.data)
            data["hardware"][name] = old["hardware"][name]
            with self.subTest(name=name), self.assertRaises(ValueError):
                review(data)

    def test_status_is_an_integer(self):
        data = deepcopy(self.data)
        data["guards"]["matrix"]["X"]["rows"]["reverse"]["replies"][0][0] = False
        with self.assertRaises(ValueError):
            review(data)

    def test_incomplete_or_stale(self):
        for path, value in (
                ("programs.B", self.data["programs"]["A"]),
                ("build.commit", "0"*64),
                ("mapping.n4b.locations.gates", 0),
                ("exports.r6c.A.files.timing", "1"*64),
                ("exports.r8.B.receipts.netmap.verified", ["map", "v"]),
                ("hardware.n4b.profiles.irq.results.rtlil.replayed.raw", 0),
                ("hardware.r6c.inputs.pipe/race.cpu.retired", 0),
                ("hardware.r8.targets.sv.mapped.sha256", "2"*64),
                ("faults.gpio_low.error", "no fault"),
                ("probes.n4b.results.sv.error", ""),
                ("guards.rows", {}),
                ("guards.matrix.X.rows.reverse.replies", []),
                ("edges.B.errors", {})):
            with self.subTest(path=path):
                data = deepcopy(self.data)
                row = data
                keys = path.split(".")
                for key in keys[:-1]:
                    row = row[key]
                self.assertIn(keys[-1], row)
                row[keys[-1]] = value
                with self.assertRaises(ValueError):
                    review(data)


class FinalProfile(unittest.TestCase):
    def test_verified_files_and_replay_count(self):
        from .production import review as profile

        checked = profile()
        self.assertEqual((checked["files"], checked["reused_replays"], checked["new_replays"]),
                         (24, 24, 0))

    def test_stale_program_changed_outputs_or_double_count(self):
        from .production import ARCHIVE, review as profile

        data = read(ARCHIVE)
        for group, key, wrong in [
            ("programs", "B", data["reused"]["from_build"]["programs"]["B"]),
            ("reused", "new_replays", 24),
            ("exports", "r8", {}),
            ("faults", "gpio_low", {}),
            ("probes", "r6c", {}),
        ]:
            with self.subTest(group=group):
                changed = deepcopy(data)
                changed[group][key] = wrong
                with self.assertRaises(ValueError):
                    profile(changed)
