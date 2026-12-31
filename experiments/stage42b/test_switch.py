"""Offline reconstruction of content keys and dependency locks without a binary."""
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.project import encoded, resolve

from . import Choice, EVIDENCE, HERE, hexdigest
from .project import Catalog


class Switches(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = Catalog(EVIDENCE)
        cls.checks = json.loads((HERE / "checks.json").read_bytes())
        cls.refs = cls.checks["cases"]

    def test_locks_and_keys(self):
        self.assertEqual(self.checks["archive_sha256"], self.catalog.sha256)
        self.assertEqual({c.name for c in self.catalog.cases}, set(self.refs))
        for choice, (context, result) in self.catalog.cases.items():
            with self.subTest(name=choice.name), TemporaryDirectory() as tmp:
                ref = self.refs[choice.name]
                files, trace, _ = self.catalog.identify(choice, ref["compiler"])
                for name, data in files.items():
                    (Path(tmp) / name).write_bytes(data)
                project = resolve(Path(tmp) / "xumi.toml")
                key = ["xumi-unit-v1", ref["compiler"], False, "@root", project.records(), project.target]
                self.assertEqual(ref["key"], hexdigest(encoded(key)))
                self.assertEqual(ref["lock"], hexdigest(encoded(project.lock())))
                self.assertEqual(ref["trace"], trace["sha256"])
                self.assertEqual(ref["output"], context["output_sha256"])
                self.assertEqual(ref["status"], result["status"])
        for field in ("key", "lock", "directory"):
            self.assertEqual(len({r[field] for r in self.refs.values()}), 46)
        self.assertEqual(Counter(r["status"] for r in self.refs.values()),
                         dict(passed=36, over_capacity=4, missing_model=6))

    def test_all_switches_and_restores(self):
        seen = set()
        steps = self.checks["steps"]
        self.assertEqual(len(steps), 106)
        for name, state in steps:
            self.assertEqual(state, "reused" if name in seen else "rebuilt")
            seen.add(name)
        self.assertEqual(seen, set(self.refs))
        self.assertEqual([key for key, state in steps[-46:]],
                         [c.name for c in reversed(self.catalog.cases)])
        for offset in (0, 14):
            for i in (0, 2, 4, 6, 8, 11):
                base, changed, restored = [row[0] for row in steps[offset+i:offset+i+3]]
                self.assertEqual(base, restored)
                self.assertEqual(sum(a != b for a, b in zip(base.split("/"), changed.split("/"))), 1)
        self.assertEqual(self.checks["errors"], dict(target="E_LOCK", image="E_LOCK", flag="E_LOCK",
                         compiler="compiler_sha256", cache_target="E_CACHE", cache_image="E_CACHE",
                         cache_flag="E_CACHE"))

    def test_different_binary_and_unmeasured_target_do_not_fall_back(self):
        with self.assertRaisesRegex(ValueError, "compiler_sha256"):
            self.catalog.identify(Choice(256, "forward_il", "original", "hx1k"),
                                  self.catalog.tools["compilers"]["default"])
        with self.assertRaisesRegex(ValueError, "no matching"):
            self.catalog.identify(Choice(8, "default_sv", "edited", "ecp5_nobram"),
                                  self.catalog.tools["compilers"]["default"])

    def test_stale_artifacts_have_the_other_images_bytes(self):
        delivery = json.loads((HERE / "delivery.json").read_bytes())
        self.assertEqual(len(delivery), 2)
        for fmt in ("sv", "il"):
            name = f"256/forward_{fmt}/edited/hx1k"
            self.assertEqual(delivery[name], dict(
                actual=self.refs[name.replace("edited", "original")]["output"],
                expected=self.refs[name]["output"],
                diagnostic=f"different file: ram.{fmt}", inputs="passed", restored="rebuilt"))
