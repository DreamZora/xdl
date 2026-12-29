import gzip
import json
import unittest

from ..stage86first import HERE as SESSION
from . import HERE
from .__main__ import review


class Combined(unittest.TestCase):
    def setUp(self):
        self.trial = json.loads(gzip.decompress((HERE / "results.json.gz").read_bytes()))

    def test_combined(self):
        review(self.trial)

    def test_session_trial_cannot_stand_in(self):
        self.trial["combined"]["build"]["compiler"] = json.loads((SESSION / "build.json").read_bytes())["compiler"]
        with self.assertRaisesRegex(ValueError, "incomplete"):
            review(self.trial)

    def test_missing_hardware(self):
        del self.trial["combined"]["checks"]["serial"]["hardware"]
        with self.assertRaisesRegex(ValueError, "incomplete"):
            review(self.trial)
