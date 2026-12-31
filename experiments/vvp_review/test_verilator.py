"""Check the observation order and the status of the independent replay."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.process import digest, save
from ..n4a.hardware.bench import bench
from .pins import challenge, layout, response
from .verilator import source


class Replay(unittest.TestCase):
    def setUp(self):
        self.tb = bench({"en": 1}, {"z": 8, "a": 1}, 2, top="Toy")
        self.model = layout(self.tb)
        self.lines = ["00000", "41234"]

    def test_uses_declared_order_and_only_expected_bits(self):
        self.assertEqual(list(self.model.outputs), ["z", "a"])
        for phase, shift in [("before", 14), ("after", 5)]:
            text, failure, name, bit = challenge(self.model, self.lines, phase)
            self.assertEqual((name, bit), ("z", 4))
            self.assertEqual(int(text.splitlines()[1], 16) ^ 0x41234, 1 << shift)
            error = response(self.model, failure)
            self.assertEqual((error["sample"], error["phase"], error["port"], error["bit"]),
                             (2, phase, "z", 4))

    def test_partial_success_after_failure_is_still_a_failure(self):
        _, failure, _, _ = challenge(self.model, self.lines, "before")
        trailer = "\n- tb.v:16: Verilog $finish\nPASS 1\n- tb.v:26: Verilog $finish\n"
        error = response(self.model, failure + trailer)
        self.assertEqual(error["status"], "mismatch")
        self.assertEqual(error["partial_marker_after_failure"], "PASS 1")
        for bad in ("", "PASS 0", "PASS 1", "PASS 2\nPASS 2", "PASS 2\n" + failure,
                    failure + "\nPASS 2", failure + trailer.replace("PASS 1", "PASS 2"),
                    "FAIL 1 before 000000001 000000000", "FAIL 2 after x 0"):
            with self.subTest(text=bad), self.assertRaises(ValueError):
                response(self.model, bad)
        self.assertEqual(response(self.model, "PASS 2\n- tb.v:26: Verilog $finish")["status"], "ok")

    def test_rejects_changed_bench_or_truncated_trace(self):
        with self.assertRaises(ValueError):
            layout(self.tb.replace("observed !== old_value", "1'b0"))
        for bad in ["00000", "00000\n0000x", "00000\n81234"]:
            with self.assertRaises(ValueError):
                self.model.read(bad)

    def test_saved_failure_is_read_only_and_requires_all_files(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = root / "inputs"
            base.mkdir()
            for name, value in {"tb.v": self.tb, "trace.hex": "\n".join(self.lines),
                                "sim": "test fixture", "compact.v": "test fixture"}.items():
                (base / name).write_text(value)
            original = dict(status="signal", returncode=-11, signal=11)
            save(root / "result.json", original)
            save(root / "request.json", dict(argv=["vvp", "sim"], expected_stdout="PASS 2",
                                              inputs={p.name: digest(p) for p in base.iterdir()}))
            _, _, prior, _, _ = source(root, True)
            self.assertEqual(prior["status"], "signal")
            self.assertEqual(prior["signal"], 11)
            (base / "trace.hex").write_text("edited")
            with self.assertRaisesRegex(ValueError, "trace.hex"):
                source(root, True)
            self.assertEqual(json.loads((root / "result.json").read_bytes()), original)

    def test_full_and_prior_failure_records(self):
        here = Path(__file__).parent
        frozen = json.loads((here / "results.json").read_bytes())["frozen"]
        counter = json.loads((here / "counter.json").read_bytes())
        self.assertTrue(counter["default"]["literal_zero"])
        self.assertEqual(counter["observed"]["first_line"], "PASS 2")
        independent, retained = (json.loads((here / name).read_bytes())
                                 for name in ("verilator.json", "retained.json"))
        self.assertEqual(independent["status"], "passed")
        self.assertIsNone(independent["prior_vvp"])
        self.assertEqual(retained["status"], "prior_failure_retained")
        self.assertEqual(retained["prior_vvp"]["status"], "timeout")
        self.assertEqual(independent["checks"], retained["checks"])
        for report in (independent, retained):
            self.assertEqual(report["simulation"], "two_state")
            self.assertEqual(report["inputs"], {name: frozen["files"][name] for name in
                                                ("compact.v", "tb.v", "trace.hex")})
            self.assertEqual(report["config_sha256"], digest(here / "index.vlt"))
            self.assertEqual(report["baseline"], {"status": "ok", "samples": 10746})
            self.assertEqual(report["bit_scc"], 0)
            for phase, sample, pin in [("before", 2, "pc"), ("after", 10746, "d_rdata")]:
                event = report["checks"][phase]
                self.assertEqual((event["phase"], event["sample"], event["port"]), (phase, sample, pin))
                self.assertEqual((event["bit"], event["expected"], event["actual"]), (16, 1, 0))
                self.assertEqual(event["status"], "mismatch")
                self.assertEqual(event["partial_marker_after_failure"], f"PASS {sample - 1}")
