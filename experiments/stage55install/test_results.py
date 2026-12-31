"""Reconstruct model predictions and recompute the paired statistics offline."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.extensions import resolve
from ..stage54perf.__main__ import ROUNDS, summarize
from .__main__ import bank, digest, product
from .measure import GROUPS

HERE = Path(__file__).resolve().parent


def archive(name):
    return json.loads((HERE / (name + ".json")).read_bytes())


def trace_digest(rows):
    return digest(b"".join(json.dumps(row, separators=(",", ":"), sort_keys=True).encode() + b"\n"
                           for row in rows))


class Install(unittest.TestCase):
    def test_runtime_and_static_substitution(self):
        default, jit = (archive("results")[key] for key in ("default", "orc"))
        self.assertFalse(any("LLVM" in name for name in default["runtime"]))
        self.assertTrue(any("LLVM" in name for name in jit["runtime"]))
        for key in ("bank", "product"):
            self.assertEqual(default[key]["physical"], jit[key]["physical"])
            for kind in ("v", "sv", "rtlil", "gates"):
                self.assertEqual(default[key]["outputs"][kind], jit[key]["outputs"][kind])
                if key == "bank" and kind in ("v", "sv"):
                    self.assertNotEqual(default[key]["physical"][kind], default[key]["outputs"][kind])

    def test_actual_package_inputs_and_predicted_traces(self):
        for prepare in (bank, product):
            with TemporaryDirectory() as tmp:
                work = Path(tmp)
                _, roots, _, traces, _ = prepare(work)
                record = resolve(roots, base=work).lock()
                locked = digest((json.dumps(record, indent=2, sort_keys=True) + "\n").encode())
            for name, report in archive("results").items():
                evidence = report[prepare.__name__]
                self.assertEqual(evidence["lock"], locked)
                expected = dict(traces)
                if name == "orc":
                    expected["orc"] = [*traces["sim"][:-1], dict(traces["sim"][-1], engine="orc")]
                for mode, rows in expected.items():
                    self.assertEqual(evidence["outputs"][mode], trace_digest(rows))
                checked = [[d, key] for key in expected for d in ("lab", "ice40")] if prepare == bank else []
                self.assertEqual(evidence["checked_models"], checked)

    def test_pairs(self):
        first, second = archive("main"), archive("recheck")
        for key in ("proof", "compilers", "inputs"):
            self.assertEqual(first[key], second[key])
        result = archive("results")["default"]
        self.assertEqual(first["compilers"]["new"], {k: result[k] for k in ("size", "sha256")})
        self.assertEqual(first["proof"]["package"], first["proof"]["verify"])
        self.assertEqual(first["proof"]["package"]["replay"], result["product"]["outputs"]["sim"])
        for report in (first, second):
            self.assertEqual(report["summary"], summarize(report["rows"]))
            for group in GROUPS:
                rows = [r for r in report["rows"] if r["group"] == group]
                self.assertEqual([r["round"] for r in rows], list(range(ROUNDS)))
                self.assertEqual([r["order"] for r in rows], ["ab", "ba"] * (ROUNDS // 2))

    def test_file_counters(self):
        audit = archive("audit")
        result = archive("results")["default"]
        self.assertEqual(audit["compiler"], result["sha256"])
        self.assertEqual(audit["sv"], result["product"]["outputs"]["sv"])
        for counts in audit["counts"].values():
            self.assertEqual(counts["exact"].get("manifest_opens", 0), 0)
            self.assertEqual(counts["native"]["manifest_opens"], 2)
            self.assertEqual(counts["exact"]["source_opens"], 5)
            self.assertEqual(counts["native"]["source_opens"], 9)
