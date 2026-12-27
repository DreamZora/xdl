import unittest
from copy import deepcopy

from .verify import BUILDS, FORMATS, compare_storage


class Isolation(unittest.TestCase):
    def setUp(self):
        names = [f"read_new_W{w}_D{d}" for w in (1, 8, 17) for d in (1, 3, 5, 8, 9)]
        names += ["collision", "mask"] + [str(i) for i in range(57)]
        self.compilers = dict(zip(BUILDS, range(4)))
        self.runs = {}
        for build in BUILDS:
            report = dict(compiler=self.compilers[build], quick=False, targets=list(FORMATS),
                          samples=12621, faults=8, designs={})
            for name in names:
                hardware = {fmt: dict(sha256="baseline") for fmt in FORMATS}
                if build in ("word", "combined"):
                    report["rtlil_forwarding"] = True
                    if not name.isdigit():
                        hardware["rtlil"]["sha256"] = "word"
                if build in ("forward", "combined") and not name.isdigit() and name != "mask":
                    for fmt in ("sv", "v"):
                        hardware[fmt]["sha256"] = "forward"
                report["designs"][name] = dict(hardware=hardware)
            self.runs[build] = report

    def test_two_switches_are_independent(self):
        changed = compare_storage(self.runs, self.compilers)
        self.assertEqual(changed["combined"], dict(sv=16, v=16, rtlil=17, gates=0))

    def test_unrelated_or_missing_change_fails(self):
        for build, name, fmt, value in [
            ("word", "mask", "rtlil", "baseline"),
            ("combined", "collision", "sv", "baseline"),
            ("combined", "mask", "gates", "word"),
            ("forward", "0", "rtlil", "word"),
        ]:
            with self.subTest(build=build, name=name, fmt=fmt):
                runs = deepcopy(self.runs)
                runs[build]["designs"][name]["hardware"][fmt]["sha256"] = value
                with self.assertRaises(ValueError):
                    compare_storage(runs, self.compilers)
