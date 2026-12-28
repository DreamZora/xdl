"""Check cross-report swaps in addition to each individual validator."""
from copy import deepcopy
from unittest import TestCase

from . import ROOT, builds, feedback, reconcile


class Join(TestCase):
    @classmethod
    def setUpClass(cls):
        receipt = builds(ROOT/"stage83build/rc2")
        first = receipt["builds"][0]
        meta, old = first["package"], receipt["baseline"]
        programs = dict(compiler=meta["compiler"], orc=first["programs"]["orc"])
        cls.index = feedback()
        cls.rows = dict(build=receipt,
                        projects=dict(**programs, package=dict(meta), physical={}),
                        systems=dict(package=dict(meta), reports=dict(f45=first["f45"])),
                        legacy=dict(package=dict(meta), repeated=[], tails={}),
                        mig=dict(programs=dict(**programs, baseline=old["compiler"])),
                        rcperf=dict(packages=dict(A=old, B=dict(meta), replica=dict(meta)),
                                    quiet=False, verdict={}))

    def test_coverage(self):
        self.assertFalse(reconcile(self.rows, self.index)["quiet"])
        for key in ("systems", "mig", "projects", "legacy", "rcperf"):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "incomplete"):
                reconcile({k: v for k, v in self.rows.items() if k != key}, self.index)

    def test_swaps(self):
        for keys in (("systems", "reports", "f45"), ("mig", "programs", "baseline"),
                     ("projects", "orc"), ("rcperf", "packages", "replica", "sha256"),
                     ("legacy", "package", "trial")):
            rows = deepcopy(self.rows)
            bad = rows
            for key in keys[:-1]:
                bad = bad[key]
            bad[keys[-1]] = "7"*64
            with self.subTest(path=keys), self.assertRaises(ValueError):
                reconcile(rows, self.index)
