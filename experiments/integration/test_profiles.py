import unittest

from ..stage83legacy import read
from . import HERE
from .profiles import validate


class ProfileSamples(unittest.TestCase):
    def setUp(self):
        self.archive = read(HERE / "profiles.json.gz")

    def test_production_matches_selected_configuration(self):
        validate(self.archive)
        self.archive["programs"]["opt"] = self.archive["programs"]["B"]
        with self.assertRaisesRegex(ValueError, "profile identity"):
            validate(self.archive)

    def test_duplicate_or_incomplete_samples(self):
        self.archive["rows"][-1] = self.archive["rows"][0]
        with self.assertRaisesRegex(ValueError, "profile order"):
            validate(self.archive)
        del self.archive["rows"][0][3]["long"]
        with self.assertRaisesRegex(ValueError, "profile sample"):
            validate(self.archive)
