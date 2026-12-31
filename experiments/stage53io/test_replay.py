"""Offline regression of retained cold failures and exact native traces."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.iceio import EARLY, MODEL, MODES, PIN, TAIL, digest, first_error, replay
from ..stage52ram import CASES
from . import COLD, HERE, LEGACY, NATIVE


class IceIO(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((HERE/"results.json").read_bytes())
        cls.cold = json.loads(COLD.read_bytes())

    def test_probe(self):
        self.assertEqual(self.data["prior"], digest(COLD))
        self.assertEqual(self.data["model"], self.cold["pin"]["source"])
        self.assertEqual(self.data["model"], MODEL)
        self.assertEqual(self.data["pin"], digest(PIN))
        self.assertEqual(set(self.data["probes"]), set(MODES))
        for mode, result in self.data["probes"].items():
            self.assertEqual(result["command"][1], MODES[mode])
            self.assertEqual(result["samples"], EARLY[mode]+TAIL)
            self.assertEqual(result["warnings"], [])
            self.assertEqual(result["init_threads"], 2 if mode == LEGACY else 0)
        pin = self.data["probes"][NATIVE]["samples"]
        self.assertEqual(pin[-2:], ["61 x x 0 0", "71 z z 0 0"])

    def test_original_and_native(self):
        cases = self.data["cases"]
        self.assertEqual(set(cases), {k for _, _, k in CASES})
        cycles = 0
        for key, row in cases.items():
            old = self.cold["cases"][key]
            for name in ("routed", "bench"):
                self.assertEqual(row[name], old[name])
            for name in ("base", "extra"):
                before, after = old[name], row[name]
                cycles += before["cycles"]
                for item in ("inputs", "expected"):
                    self.assertEqual(after[item], before[item])
                self.assertEqual(after[LEGACY]["trace"], before["original"]["sha256"])
                self.assertEqual(after[LEGACY]["first_error"]["actual"], before["original"]["first"]["actual"]+"\n")
                self.assertEqual(after[LEGACY]["init_threads"], old["active"]["ICESTORM_LC"])
                self.assertEqual(after[LEGACY]["status"], "mismatch")
                self.assertEqual(after[NATIVE], dict(status="match", first_error=None, init_threads=0,
                                                    trace=before["control"]["sha256"]))
                self.assertEqual(after[NATIVE]["trace"], before["expected"])
            failed = row["fault"][NATIVE]
            self.assertEqual(failed["status"], "mismatch")
            self.assertEqual(failed["trace"], old["fault"]["sha256"])
            self.assertEqual(failed["first_error"]["line"], 9)
            self.assertEqual(failed["first_error"]["actual"], old["fault"]["first"]["actual"]+"\n")
        self.assertEqual(cycles, 166368)

    def test_first_mismatch(self):
        self.assertIsNone(first_error("x z\n", "x z\n"))
        self.assertEqual(first_error("0\nx\n", "0\n0\n"), dict(line=2, actual="x\n", expected="0\n"))
        self.assertEqual(first_error("ok\n", "ok\nend\n"), dict(line=2, actual=None, expected="end\n"))
        self.assertEqual(first_error("ok\nextra\n", "ok\n")["line"], 2)
        self.assertEqual(first_error("ok\r\n", "ok\n")["line"], 1)
        with self.assertRaisesRegex(ValueError, "E_EMPTY"):
            first_error("", "")

    def test_no_auto_or_unverified_model(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp)/"output"
            args = dict(model=PIN, netlist=PIN, bench=PIN, inputs=[], expected=PIN, out=out)
            for mode, error in [("auto", "E_MODE"), (NATIVE, "E_MODEL")]:
                with self.assertRaisesRegex(ValueError, error):
                    replay(mode=mode, **args)
            self.assertFalse(out.exists())
