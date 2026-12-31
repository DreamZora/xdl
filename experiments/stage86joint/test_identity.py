"""A compiler change must alter only the explicitly checked identity fields."""
from copy import deepcopy
import unittest

from xumi_tools.project import encoded
from ..stage86edits import RC2, sha
from .identity import verify


class Identity(unittest.TestCase):
    def setUp(self):
        self.compiler = sha(b"different compiler")
        inputs = {n: [{"source": n}, None] for n in ("@root", "arb", "tx")}
        rows = []
        for i, tool in enumerate((RC2, self.compiler, RC2, self.compiler)):
            units = {name: dict(key=sha(encoded(["xdl-unit-v1", tool, False, name, *spec])),
                                state="rebuilt" if i < 2 else "reused", signature=name)
                     for name, spec in inputs.items()}
            rows.append(dict(compiler_sha256=tool, units=units))
        self.case = dict(rows=rows, lock="stable", inputs=inputs)
        self.project = dict(lock="stable", build=self.rendered(rows[0]))

    @staticmethod
    def rendered(raw):
        report = deepcopy(raw)
        for rec in report["units"].values():
            del rec["state"]
        return sha(encoded(report))

    def test_new_report_must_be_reconstructible(self):
        actual = verify(self.case, self.compiler, self.project)
        self.assertNotEqual(actual, self.project["build"])
        self.assertEqual(actual, self.rendered(self.case["rows"][1]))

    def test_wrong_key_does_not_count_as_rebuild(self):
        base, trial = self.case["rows"][:2]
        trial["units"]["arb"]["key"] = base["units"]["arb"]["key"]
        with self.assertRaisesRegex(ValueError, "unit key"):
            verify(self.case, self.compiler, self.project)

    def test_artifact_difference_is_not_an_identity_difference(self):
        for row in self.case["rows"][1::2]:
            row["units"]["tx"]["signature"] = "different"
        with self.assertRaisesRegex(ValueError, "report change"):
            verify(self.case, self.compiler, self.project)

    def test_shared_cache_requires_independent_builds(self):
        self.case["rows"][1]["units"]["@root"]["state"] = "reused"
        with self.assertRaisesRegex(ValueError, "isolation"):
            verify(self.case, self.compiler, self.project)
