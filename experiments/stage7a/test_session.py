"""Reject stale diagnostics, miscounted definitions and divergent artifacts."""

import json
import subprocess
import unittest

from .session import BASE, WIDE, check_cache, compare, REBUILT


class SessionTests(unittest.TestCase):
    def test_distinct_reused_definitions(self):
        self.assertEqual([len(v) for v in REBUILT.values()], [0, 1, 3, 5])
        reused = ["Counter$W$16", "Lane$W$16"]
        row = dict(ok=True, top="Pair", rebuilt=list(WIDE), reused=reused)
        check_cache(row, WIDE, {"W": 16})
        for stale in (reused[:1] * 2, reused * 2, list(BASE - WIDE)):
            with self.assertRaises(ValueError):
                check_cache(row | dict(reused=stale), WIDE, {"W": 16})

    def test_location_and_failed_artifact(self):
        details = ("E_CONSTRAINT", "Pair.wide", "Lane.xdl:3:")
        message = "Lane.xdl:3:3: E_CONSTRAINT: Pair.wide"
        error = subprocess.CompletedProcess([], 1, "", message + "\n")
        row = dict(ok=False, error=message)
        compare(row, error, "sv", details)
        for bad in (row | dict(error=message.replace(":3:", ":1:")), row | dict(sv="old")):
            with self.assertRaises(ValueError):
                compare(bad, error, "sv", details)

    def test_divergent_artifacts(self):
        for mode, old, new in (("ir", {"line": True}, {"line": 1}), ("v", "a", "a\n")):
            clean = subprocess.CompletedProcess([], 0, json.dumps(new) if mode == "ir" else new, "")
            with self.assertRaises(ValueError):
                compare({mode: old}, clean, mode, ())


if __name__ == "__main__":
    unittest.main()
