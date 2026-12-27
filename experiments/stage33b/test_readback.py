"""Offline tests of the oracle and evidence. Real configuration replay is a separate command."""

import gzip
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import audit, oracle
from ..r8.generate import named_domain
from .__main__ import CASES, EXAMPLES, HERE, digest


class Oracle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.trace = "".join(f"{s} {phase} {bits}\n" for s, phase, bits in oracle.expected())
        cls.trace += f"END {oracle.STEPS}\n"

    def test_frames(self):
        self.assertIsNone(oracle.check(self.trace))
        self.assertEqual(oracle.receive(self.trace), dict(starts=[156, 656, 1156], payload_hex="52380a"))
        with self.assertRaisesRegex(ValueError, "framing"):
            lines = self.trace.splitlines()
            i = next(i for i, line in enumerate(lines) if line.startswith("631 I "))
            lines[i] = lines[i][:9] + "0" + lines[i][10:]
            oracle.receive("\n".join(lines))

    def test_order_and_eof(self):
        for bad in (self.trace.splitlines()[1:], self.trace.replace("0 S ", "0 P ", 1).splitlines(),
                    self.trace.splitlines()[:-1]):
            with self.assertRaises(ValueError):
                oracle.check("\n".join(bad))

    def test_contention_and_release(self):
        for phase, want in (("12 X ", "x"), ("16 S ", "z")):
            mismatch = oracle.check(self.trace.replace(phase + want, phase + "0", 1))
            self.assertEqual((mismatch["pin"], mismatch["expected"]), (87, want))

    def test_every_pin_can_fail(self):
        for i, pin in enumerate(oracle.PINS):
            trace = self.trace[:4+i] + "x" + self.trace[5+i:]
            self.assertEqual(oracle.check(trace)["pin"], pin)

    def test_archive(self):
        cases = json.loads((HERE/"results.json").read_text())["cases"]
        self.assertEqual(len(cases), 3)
        self.assertEqual(len({c["sha256"]["pins.bin"] for c in cases.values()}), 3)
        for key, _, _, mismatch in CASES:
            record = cases[key]
            expected = record["sha256"]
            self.assertEqual(record["decoded_first_mismatch"], mismatch)
            data = gzip.decompress((HERE/f"{key}.bin.gz").read_bytes())
            self.assertEqual(len(data), 32220)
            self.assertEqual(hashlib.sha256(data).hexdigest(), expected["pins.bin"])
            for name in ("Peripheral.xdl", "pins.sv", "bench.sv"):
                self.assertEqual(digest(HERE/name), expected[name])
            self.assertEqual(digest(EXAMPLES/"r8/BoardIo.xdl"), expected["BoardIo.xdl"])
            for source, name in (("uart/UartTx.xdl", "UartTx.xdl"), ("fifo2/next.xdl", "Fifo2.xdl")):
                text = named_domain((EXAMPLES/source).read_text())
                self.assertEqual(hashlib.sha256(text.encode()).hexdigest(), expected[name])
            with TemporaryDirectory() as tmp:
                oracle.prepare(Path(tmp))
                for name in ("events.jsonl", "stimulus.txt"):
                    self.assertEqual(digest(Path(tmp)/name), expected[name])
        nominal = cases["nominal"]
        self.assertEqual(digest(HERE/"board.pcf"), nominal["sha256"]["board.pcf"])
        expected = hashlib.sha256(self.trace.encode()).hexdigest()
        self.assertEqual(nominal["sha256"]["decoded.log"], expected)
        self.assertEqual(nominal["trace_sha256"], dict.fromkeys(["rtl", "mapped", "routed", "decoded"], expected))


class Audit(unittest.TestCase):
    def test_model_must_have_behavior(self):
        for text in ("", "module SB_IO ();\nendmodule"):
            with self.assertRaisesRegex(ValueError, "missing behavior"):
                audit.coverage({"pad": {"type": "SB_IO"}}, text)

    def test_decoder_driver_proof(self):
        log = "Single-driver-check failed for 1 nets:\n  n1 has 0 drivers: []"
        good = "assign n1 = /* CARRY  1  2  3 */ a & b;\n"
        self.assertEqual(audit.drivers(good, log), ["n1"])
        for bad in ("", good + good, "assign n1 = 0;"):
            with self.assertRaises(ValueError):
                audit.drivers(bad, log)
        with self.assertRaises(ValueError):
            audit.drivers(good, log.replace("1 nets", "2 nets"))

    def test_moved_site_and_extra_logic(self):
        cells = {"c": dict(type="ICESTORM_LC", attributes={"NEXTPNR_BEL": "X1/Y2/lc3"},
                           parameters=dict(DFF_ENABLE="1", CARRY_ENABLE="1"))}
        good = "/* FF 1 2 3 */ always ... /* CARRY 1 2 3 */ ... /* LUT 1 2 3 */ ..."
        self.assertEqual(audit.sites(cells, good)["FF"], 1)
        for bad in (good.replace("FF 1", "FF 2"), good + " /* LUT 4 5 6 */ n1 & n2;"):
            with self.assertRaises(ValueError):
                audit.sites(cells, bad)
