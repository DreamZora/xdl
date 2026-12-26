"""End-to-end regression cases for reset feedback and address changes."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import firmware, live, replay, system


class MCU(unittest.TestCase):
    def test_restore_after_relocating_the_guard(self):
        for name, word in (("full", 1025), ("moved", 2049), ("moved", 2049), ("full", 1025)):
            with self.subTest(profile=name), TemporaryDirectory() as tmp:
                _, graph, _ = replay.project(Path(tmp), name)
                guard = "AxiBridge$CLEAR_WORD$" + str(word)
                self.assertIn(guard, graph)
                self.assertEqual(graph["CoreAxi"]["bridge"], guard)

    def test_watchdog_resets_live_outputs_and_reboots_once(self):
        rows = system.trace("full", firmware.expected(True), reboot=True)
        result = live.restart(rows)
        self.assertEqual((result["reset"], result["exit_at"]), (476, 1615))
        for n, pin in ((475, "wd_cause"), (476, "gpio_out"), (476, "cs_n")):
            broken = rows.copy()
            ins, after, old = rows[n-1]
            broken[n-1] = ins, after | {pin: 1 - after[pin]}, old
            with self.assertRaisesRegex(ValueError, "watchdog"):
                live.restart(broken)
