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

    def test_candidate(self):
        self.verify("candidate",
                    "3ce5676c5fca6ea6b6458741b53cf58985a843a4c4d7447a9ca09dbcdca2b32a",
                    "54987ee3a0536048df6c32feacf428e3cc2361622df8114b78e8e8af98cdff2b",
                    "41ded79291b9664ee0a7c26e9f08cfc6faf7a7af75b9db4024746a24ac8a1c2a")

    def test_rebuilt_products(self):
        old, new = [read(HERE/name/"results.json") for name in ("preview", "candidate")]
        self.assertNotEqual(old["compiler_sha256"], new["compiler_sha256"])
        self.assertEqual((old["version"], new["version"]), ("xdl 0.6.0", "xdl 1.0.0-rc.1"))
        for key in ("sv", "reference_sha256", "tools"):
            self.assertEqual(old[key], new[key])
        for key in ("__init__.py", "__main__.py", "cost.py", "archive.py"):
            self.assertEqual(old["runner"][key], new["runner"][key])

        def products(data):
            cost = data["cost"]
            exports = cost["cold"] | {k: cost[k] for k in ("simulation", "buffers_cold")}
            return cost["counts"], {k: (v["bytes"], v["sha256"]) for k, v in exports.items()}

        self.assertEqual(products(old), products(new))
