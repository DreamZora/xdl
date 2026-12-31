"""Cheap archive checks complement the source and fixture rebuild in report.audit."""
import unittest

from ..stage74 import digest
from ..stage82cpu.report import collect
from ..stage82delivery import read
from . import HERE, historical
from .manifest import reference
from .report import bad_inputs, edge


class CandidateWindows(unittest.TestCase):
    def test_frozen_windows(self):
        base = HERE/"rc2"
        report = base/"summary.json"
        self.assertEqual(digest(report), "75862e3856760e47d40d10129dd816a3389bde5a31513fb7e67d81c33feecada")
        result = read(report)
        root = base/"shared"
        self.assertEqual(result["files"], {p.name: digest(p) for p in root.iterdir() if p.is_file()})
        actual = read(root/"manifest.json.gz")["packages"]
        self.assertEqual(actual, result["packages"])
        self.assertEqual([actual[k] for k in ("B", "replica")],
                         [b["package"] for b in historical("stage83build/rc2/results.json")["builds"]])
        expected = dict(binaries=[actual[k]["compiler"] for k in "AB"], cases=reference()["cases"])
        edge(read(root/"edge.json.gz"), expected)
        self.assertEqual(collect(root, expected=expected), result["delivery"])
        self.assertEqual({k for k, v in result["verdict"].items() if v != "uncertain"},
                         {"duplicate.n4b", "delivery.n4b"})
        self.assertFalse(result["quiet"])
        self.assertEqual(set(result["verdict"].values()), {"faster", "uncertain"})

    def test_duplicate_inputs(self):
        errors = read(HERE/"rc2/shared/rss.json")["duplicate"]
        bad_inputs(errors)
        errors["r6c"]["error"] = errors["n4b"]["error"]
        with self.assertRaises(ValueError):
            bad_inputs(errors)
        errors.pop("r6c")
        with self.assertRaises(ValueError):
            bad_inputs(errors)
