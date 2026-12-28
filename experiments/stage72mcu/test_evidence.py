"""Replay every recorded release case offline and pin the complete evidence."""
import unittest

from ..stage7d.measure import digest
from . import HERE, INPUTS, read
from .archive import audit


class Evidence(unittest.TestCase):
    def verify(self, name, program, report, raw):
        root = HERE/name
        self.assertEqual(digest(root/"results.json"), report)
        self.assertEqual(digest(root/"raw.json.gz"), raw)
        audit(root, program)
        data = read(root/"results.json")
        compiler = data["runs"]["r5"]["args"][3]
        for key, (module, _) in INPUTS.items():
            args = data["runs"][key]["args"]
            self.assertEqual(args[:5], ["-m", "experiments."+module, "--compiler", compiler, "--json"])
            self.assertTrue(args[5].endswith("/"+key+".json"))
            extra = ["--jobs", str(data["jobs"])] if key == "r7hw" else []
            self.assertEqual(args[6:], ["--quick"] if key == "short" else extra)

    def test_preview(self):
        self.verify("preview",
                    "5011bb6bf4b8302698572d7b216deaf83d9b51e46974fb496756e112115ea616",
                    "9bdf58cd52ce93f0cb1fd693f51232a5071344f0889a62505fa46df52144fe93",
                    "53c950bc171de2e4a69946d2019998efec72ac71efea2b70dd2c403fd99bf4e2")
