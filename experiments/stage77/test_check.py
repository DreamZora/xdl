from copy import deepcopy
import unittest
from .__main__ import validate


def cases(keys):
    return dict.fromkeys(keys.split(), True)


def original():
    meta = dict(compiler="a", commit="rev")
    programs = dict(static="a", orc="b")
    common = dict(compiler_sha256="a", quick=False, static_verified=True)
    groups = {
        "f45": dict(binaries=programs),
        "language": dict(identity=dict(programs=programs, commit="rev"), suites=cases(
            "arithmetic compat edits errors memory multiclock names public ranges source_map widths")),
        "timing/stage69": dict(compiler=dict(sha256="a"), trials=cases(
            "m1-related m1-reviewed m2-related m2-reviewed m3-related m3-reviewed")),
        "timing/stage69multi": dict(tools=dict(xdl=dict(sha256="a"))),
        "forward": dict(compiler="a"),
        "banked": dict(compiler="a", cases=cases("LineTap RouteLookup")),
        "mcu": dict(**common, runs=cases("cache dma irq priority r5 r7hw shared short traps")),
        "npu": dict(**common, projects=cases("irq irq_retry poll poll_retry")),
        "fpga": dict(quick=False, binary=dict(sha256="a", static=True),
                     **cases("short machine hardware ice ecp")),
        "scale": dict(compiler="a", quick=False, native=cases("n4b r6c r8"),
                      scale=cases("r6c_matrix tree n4b_poll r8_handoff")),
    }
    return meta, groups

class Inventory(unittest.TestCase):
    def test_suite_coverage(self):
        meta, groups = original()
        validate(groups, meta)
        for name in groups:
            with self.subTest(missing=name), self.assertRaises(KeyError):
                validate({k: v for k, v in groups.items() if k != name}, meta)

    def test_smoke_and_stale(self):
        meta, groups = original()
        for name in ("mcu", "npu", "fpga", "scale"):
            copy = deepcopy(groups)
            copy[name]["quick"] = True
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "smoke"):
                validate(copy, meta)
        for name, key in (("forward", "compiler"), ("banked", "compiler"),
                          ("mcu", "compiler_sha256"), ("npu", "compiler_sha256")):
            copy = deepcopy(groups)
            copy[name][key] = "another"
            with self.subTest(name=name), self.assertRaises(ValueError):
                validate(copy, meta)

    def test_lost_configuration(self):
        meta, groups = original()
        for key, field in (("language", "suites"), ("timing/stage69", "trials"),
                           ("npu", "projects"), ("mcu", "runs"), ("scale", "native")):
            copy = deepcopy(groups)
            copy[key][field].popitem()
            with self.subTest(suite=key), self.assertRaises(ValueError):
                validate(copy, meta)

class FeedbackReview(unittest.TestCase):
    def test_release_assignments(self):
        from pathlib import Path
        import re

        docs = Path(__file__).resolve().parents[2] / "docs"
        report = (docs / "feedback-rc1.md").read_text()
        plan = (docs / "feedback-results.md").read_text()
        for k, text in re.findall(r"(?ms)^## (\d+) (.*?)(?=^## |\Z)", report):
            row = re.search(r"^\| " + k + r" [^|]+\| ([^|]+) \|", plan, re.M)[1]
            self.assertEqual(set(re.findall(r"F\d+", row)), set(re.findall(r"^\| (F\d+) ", text, re.M)))
        self.assertEqual(sorted(re.findall(r"^\| (F\d+) ", report, re.M)),
                         [f"F{i:02d}" for i in range(1, 47)])
