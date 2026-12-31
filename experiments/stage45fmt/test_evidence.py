"""Rebuild the source edits and expected trace without using the compiler."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.editor.syntax import format_text
from xumi_tools.project import digest, encoded
from .__main__ import CASES, HERE, TARGETS, normalize, prepare


class RoundTrip(unittest.TestCase):
    def test_edits_and_event_logs(self):
        cases = json.loads((HERE/"results.json").read_bytes())["cases"]
        self.assertEqual(set(cases), set(CASES))
        self.assertEqual(cases["logical_project/workspace"]["stale"], "E_LOCK")
        for fixture, names in CASES.items():
            report = cases[fixture]
            with self.subTest(fixture=fixture), TemporaryDirectory() as scratch:
                work = Path(scratch)/"run"
                prepare(work, fixture, names)
                self.assertEqual(set(report["edits"]), set(names))
                for name in names:
                    record = report["edits"][name]
                    self.assertEqual(record["before"], digest(work/name))
                    candidate = format_text((work/name).read_bytes().decode())
                    self.assertEqual(record["after"], sha256(candidate.encode()).hexdigest())
                    self.assertNotEqual(record["before"], record["after"])
                path = work/"inputs.jsonl"
                self.assertEqual(report["inputs"], digest(path))
                rows = []
                for i, line in enumerate(path.read_bytes().splitlines(), 1):
                    row = json.loads(line)
                    if "events" in report:
                        rows.append(dict(event=i, after=row["expect"]))
                    else:
                        rows.append(dict(sample=i, before=row.get("before"), after=row["expect"]))
                self.assertEqual(report["checked"], len(rows))
                count = "events" if "events" in report else "samples"
                rows.append({count: len(rows), "checked": len(rows), "status": "ok", "engine": "interpreter"})
                self.assertEqual(report["trace"], sha256(encoded(rows)).hexdigest())
                self.assertEqual(set(report["artifacts"]), set(TARGETS))
                for value in report["artifacts"].values():
                    self.assertRegex(value, r"^[0-9a-f]{64}$")
                # This small RAM emits identical source-free RTL in both dialects.
                formats = report["artifacts"]
                self.assertEqual(formats["sv"] == formats["v"], fixture == "stage15")

    def test_keep_line_paths_and_hardware_changes(self):
        a = {"at": dict(column=2, end_column=8, line=3, file="a.xum", kind="input"), "op": "and"}
        b = dict(a, at=dict(a["at"], column=4, end_column=10))
        self.assertEqual(normalize(a), normalize(b))
        for change in (dict(file="b.xum"), dict(line=4), dict(kind="output")):
            self.assertNotEqual(normalize(a), normalize(dict(b, at=dict(b["at"], **change))))
        self.assertNotEqual(normalize(a), normalize(dict(b, op="or")))
