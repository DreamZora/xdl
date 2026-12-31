from hashlib import sha256
import json
from pathlib import Path
import unittest

from xumi_tools.editor.syntax import format_text
from xumi_tools.project import encoded
from ..stage6a.oracle import vectors_text
from ..stage45fmt.__main__ import TARGETS
from ..stage52public import cases
from .test_layout import FUNCTION, PUBLIC


class Archive(unittest.TestCase):
    def test_independent_inputs_and_complete_traces(self):
        report = json.loads(Path(__file__).with_name("results.json").read_text())
        data = report["cases"]
        public = [case for case, _ in cases()]
        self.assertEqual(set(data), {"Pick", *(case.key for case in public)})
        self.assertEqual(data["Pick"]["samples"], 64)
        self.assertEqual(data["Pick"]["formatted"], sha256(format_text(FUNCTION).encode()).hexdigest())
        self.assertEqual(sum(row["samples"] for row in data.values()), 1970)
        for row in data.values():
            self.assertEqual(set(row["artifacts"]), {"trace", *TARGETS})
        for case in public:
            row = data[case.key]
            self.assertEqual(row["samples"], len(case.vectors))
            source = (PUBLIC / f"{case.name}.xum").read_bytes()
            self.assertEqual(row["formatted"], sha256(source).hexdigest())
            self.assertEqual(row["inputs"], sha256(vectors_text(case).encode()).hexdigest())
            expected = [dict(sample=i, before=old if i > 1 else None, after=new)
                        for i, (_, new, old) in enumerate(case.vectors, 1)]
            n = len(expected)
            expected.append(dict(engine="interpreter", status="ok", samples=n, checked=n))
            self.assertEqual(row["artifacts"]["trace"], sha256(encoded(expected)).hexdigest())

    def test_preview_counts_and_rejections(self):
        report = json.loads(Path(__file__).with_name("results.json").read_text())
        self.assertEqual(report["templates"], {
            "active": {"A": 2, "Cell": 3},
            **{key: {"A": "unchecked", "Cell": "unchecked"} for key in ("branch", "empty", "capture")}
        })
