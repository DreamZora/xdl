import json
import unittest

from . import FIELDS, HERE, check


class MergedReports(unittest.TestCase):
    def test_reconstruct_fresh_reports(self):
        record = json.loads((HERE/"hardware.json").read_bytes())
        for stage in FIELDS:
            path = HERE.parent/("stage"+stage)/("report.json" if stage.startswith("35") else "results.json")
            data = path.read_bytes()
            old = json.loads((HERE.parent/"stage35a/report.json").read_bytes())["tools"]["xdl"]
            trial = data.replace(old.encode(), record["baseline"].encode())
            self.assertEqual(check(stage, trial, record["baseline"], record["candidate"]),
                             record["reports"][stage])

    def test_wrong_compiler_and_changed_results(self):
        raw = (HERE.parent/"stage36d/results.json").read_bytes()
        report = json.loads(raw)
        a, b = (report["compilers"][k] for k in ("baseline", "candidate"))
        for default, trial in ((a, a), (b, a), (a, "0"*64)):
            with self.assertRaisesRegex(ValueError, "build"):
                check("36d", raw, default, trial)
        report["hardware"]["sv"]["init_bits"] -= 1
        with self.assertRaisesRegex(ValueError, "results"):
            check("36d", json.dumps(report).encode(), a, b)

    def test_changed_tool_is_not_a_compiler_change(self):
        report = json.loads((HERE.parent/"stage35b/report.json").read_bytes())
        digest = report["tools"]["xdl"]["sha256"]
        report["tools"]["sta"]["sha256"] = "0"*64
        with self.assertRaisesRegex(ValueError, "tools"):
            check("35b", json.dumps(report).encode(), digest, "1"*64)
