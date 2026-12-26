"""Report comparison must not discard behavioral or provenance data."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..stage7d.measure import digest
from .verify import GROUPS, compare


class Replay(unittest.TestCase):
    def test_volatile_fields(self):
        base = Path(__file__).parent
        hashes = json.loads((base / "widths/results.json").read_text())["sha256"]
        orc = json.loads((base / "elastic/results.json").read_text())["engines"]["orc"]
        builds = dict(compiler=hashes["original"], candidate=hashes["candidate"],
                      candidate_orc=hashes["candidate_orc"], orc=orc)
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            reports = {}
            for name in (n for tasks in GROUPS.values() for n in tasks):
                path = folder / (name + ".json")
                path.write_bytes((base / name / "results.json").read_bytes())
                reports[name] = digest(path)
            ref = dict(quick=False, reports=reports, binaries=builds)
            summary = folder / "summary.json"
            summary.write_text(json.dumps(ref))
            self.assertEqual(compare(folder), 10)
            path = folder / "known.json"
            data = json.loads(path.read_text())
            data["cases"]["mixed"]["samples"][0]["bits"]["cli_ns"] += 1
            path.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "changed file"):
                compare(folder)
            reports["known"] = digest(path)
            summary.write_text(json.dumps(ref))
            self.assertEqual(compare(folder), 10)
            data["cases"]["storage"]["words"]["partial"] += 1
            path.write_text(json.dumps(data))
            reports["known"] = digest(path)
            summary.write_text(json.dumps(ref))
            with self.assertRaisesRegex(ValueError, "known differs"):
                compare(folder)
