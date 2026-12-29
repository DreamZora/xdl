import os
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from ..stage18.__main__ import static_environment


class StaticProfile(TestCase):
    @patch.dict(os.environ, {"CARGO_ENCODED_RUSTFLAGS": "stale"}, clear=True)
    def test_version_isolation(self):
        current = static_environment(Path("/root/build"), "1.0.1")
        previous = static_environment(Path("/root/build"), "1.0.0")
        for env in current, previous:
            self.assertIn("+crt-static", env["RUSTFLAGS"])
            self.assertNotIn("CARGO_ENCODED_RUSTFLAGS", env)
        self.assertEqual(current["CARGO_PROFILE_RELEASE_LTO"], "fat")
        self.assertEqual(current["CARGO_PROFILE_RELEASE_PANIC"], "unwind")
        self.assertIn("pack-relative-relocs", current["RUSTFLAGS"])
        self.assertNotIn("pack-relative-relocs", previous["RUSTFLAGS"])
        self.assertNotIn("CARGO_PROFILE_RELEASE_LTO", previous)
