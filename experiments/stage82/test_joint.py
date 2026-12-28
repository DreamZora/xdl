"""Changing program stamps, dropping phases or replacing observed artifacts must fail."""
from unittest import TestCase

from . import HERE, ARCHIVES, compare, read


class Joint(TestCase):
    def setUp(self):
        self.summary = read(HERE/"summary.json")
        self.compiler = self.summary["compiler"]
        self.orc = self.summary["orc"]
        # Offline reconstruction of the expected values only. Actual binaries
        # are exercised by the separate stage82 entry point.
        self.reports = {k: read(HERE.parent/f) for k, f in ARCHIVES.items()}
        for key, data in self.reports.items():
            if key == "patch":
                data["identity"].update(compiler=self.compiler, orc=self.orc)
            elif key == "editor":
                data["compilers"] = [self.compiler]
            else:
                data["compiler"] = self.compiler

    def test_sealed_results(self):
        self.assertEqual(compare(self.reports, self.compiler, self.orc), self.summary)

    def test_wrong_compiler(self):
        self.reports["initial"]["compiler"] = "a"*64
        with self.assertRaisesRegex(ValueError, "initial program"):
            compare(self.reports, self.compiler, self.orc)

    def test_wrong_orc(self):
        with self.assertRaisesRegex(ValueError, "patch program"):
            compare(self.reports, self.compiler, self.compiler)

    def test_missing_system(self):
        self.reports["systems"]["cases"].pop("n4b")
        with self.assertRaisesRegex(ValueError, "systems differs"):
            compare(self.reports, self.compiler, self.orc)

    def test_missing_mode(self):
        self.reports["patch"]["phases"]["modified"]["modes"].pop("post-off")
        with self.assertRaisesRegex(ValueError, "patch differs"):
            compare(self.reports, self.compiler, self.orc)

    def test_changed_fault(self):
        self.reports["initial"]["faults"]["threshold"]["first"]["event"] += 1
        with self.assertRaisesRegex(ValueError, "initial differs"):
            compare(self.reports, self.compiler, self.orc)
