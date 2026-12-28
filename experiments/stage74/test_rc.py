"""Keep both published release identities and cross-check the CPU observations."""
import gzip
import json
from pathlib import Path
import unittest

from ..stage7d.measure import digest
from .process import summarize
from .report import validate
from .support import match

RC = Path(__file__).parent / "rc"


class Candidate(unittest.TestCase):
    def test_release(self):
        raw = json.loads(gzip.decompress((RC / "runs.json.gz").read_bytes()))
        summary = json.loads((RC / "summary.json").read_bytes())
        self.assertEqual(validate(raw), summary["cases"])
        self.assertEqual(digest(RC / "runs.json.gz"), summary["digest"])
        preview = json.loads((RC.parents[1] / "stage72/preview/release.json").read_bytes())
        self.assertEqual(raw["tools"]["base"]["compiler"], preview["sha256"]["xdl"])
        self.assertEqual(raw["tools"]["test"]["version"], "xdl 1.0.0-rc.1")
        self.assertEqual(raw["tools"]["test"]["compiler"],
                         "3ce5676c5fca6ea6b6458741b53cf58985a843a4c4d7447a9ca09dbcdca2b32a")
        evidence = json.loads(gzip.decompress((RC / "support.json.gz").read_bytes()))
        match(raw["tools"], evidence["reports"], evidence["maps"])
        cpu = json.loads((RC / "process.json").read_bytes())
        self.assertEqual(cpu["summary"], summarize(cpu))
        for label, tools in raw["tools"].items():
            self.assertEqual(cpu["tools"][label], {k: tools[k] for k in ("compiler", "probe")})
            for name, case in raw["cases"].items():
                value = evidence["reports"][label]["probe"]["cases"][name]
                self.assertEqual(case["input"]["trace"], value["sha256"])

    def test_followup(self):
        from .focus import select, summarize as review
        data = json.loads(gzip.decompress((RC / "focus.json.gz").read_bytes()))
        raw = json.loads(gzip.decompress((RC / "runs.json.gz").read_bytes()))
        table = validate(raw)
        self.assertEqual(data["tools"], raw["tools"])
        self.assertEqual(select(table), dict(uart=["kernel"], pipe=["cli"], r6c=["four_checked"],
                                            n4b=["dual_checked"], r8=["session", "kernel"]))
        self.assertEqual(review(table, data["runs"]), data["summary"])
        data["runs"]["r8"].pop()
        with self.assertRaises(ValueError):
            review(table, data["runs"])

    def test_dual_and_v1_cpu(self):
        from .pair import summarize as cpu_pair
        raw = json.loads(gzip.decompress((RC / "runs.json.gz").read_bytes()))
        info = json.loads((RC / "pair.json").read_bytes())
        self.assertEqual(info["tools"], {k: v["compiler"] for k, v in raw["tools"].items()})
        self.assertEqual(info["vectors"], raw["cases"]["r8"]["input"]["checked"])
        self.assertEqual(info["summary"], cpu_pair(info["runs"]))
        info["runs"]["n4b"][0]["ns"]["total"][0] += 1
        with self.assertRaises(ValueError):
            cpu_pair(info["runs"])
