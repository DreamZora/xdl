import json
from unittest import TestCase

from ..holdout import original
from . import BEFORE, CASES, CURRENT, HERE, expected
from .__main__ import digest, verify


class MaskMerge(TestCase):
    def test_all_completions(self):
        self.assertEqual(len(CASES), 27)
        self.assertEqual(expected("x11"), "1x")
        self.assertEqual(expected("0x0"), "00")
        self.assertEqual(expected("11x"), "10")
        self.assertEqual(expected("01x"), "xx")
        data = json.loads((HERE / "results.json").read_bytes())
        self.assertEqual(data["probe"], digest(original(HERE) / "Unknown.xdl"))
        verify(data)
        data["after"]["traces"]["sv"][CASES.index("11x")] = "x0"
        with self.assertRaisesRegex(ValueError, "11x"):
            verify(data)

    def test_archives(self):
        old = json.loads((HERE.parent / "narrow_fix/current13.json").read_bytes())
        current = json.loads((HERE / "after13.json").read_bytes())
        for report, source in ((old, BEFORE), (current, CURRENT)):
            self.assertEqual(report["files"]["trial/XMaskMerge.xdl"], digest(source))
        self.assertEqual(old["cases"].keys(), current["cases"].keys())
        for key, row in old["cases"].items():
            new = current["cases"][key]
            if not key.startswith("XMaskMerge"):
                self.assertEqual(row, new)
                continue
            for field in ("vectors", "rows", "first_difference", "interpreter", "orc"):
                self.assertEqual(row[field], new[field])
            if not row["first_difference"]:
                width = int(key.split("_W")[1])
                for fmt, before in row["hardware"].items():
                    after = new["hardware"][fmt]
                    self.assertEqual(after["combinational"]-before["combinational"], 4*width)
                    self.assertEqual(after["flops"], 0)
