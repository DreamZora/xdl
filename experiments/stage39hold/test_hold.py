"""Offline checks for the independent oracle, sources and all evidence rows."""
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from . import oracle
from .exercise import HERE, FORMATS, EDITS, digest, trace
from .paths import support


class HoldTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE/"results.json").read_bytes())

    def test_frozen_inputs(self):
        files = [HERE/"bench.sv", HERE/"oracle.py", *(HERE/"project").iterdir()]
        self.assertEqual(self.report["inputs"], {str(p.relative_to(HERE)): digest(p) for p in files})
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(oracle.prepare(root), self.report["counts"])
            self.assertEqual(self.report["stimuli"], {p.name: digest(p) for p in root.iterdir()})
        pins = [line.split()[1:] for line in (HERE/"project/pins.pcf").read_text().splitlines()]
        self.assertEqual(len({p[0] for p in pins}), 46)
        self.assertEqual(len({p[1] for p in pins}), 46)
        bench = re.findall(r"\.pin_(\d+)\(([^)]+)\)", (HERE/"bench.sv").read_text())
        self.assertCountEqual(bench, [(number, name) for name, number in pins])

    def test_protocol(self):
        rows = list(oracle.rows())
        self.assertEqual(len(rows), 4735)
        sent = [(n, r["expect"]) for n, r in enumerate(rows, 1) if r["expect"]["emit_valid"]]
        self.assertEqual(len(sent), 1122)
        self.assertEqual(sent[:2], [(4, dict(emit_valid=1, label=3, payload=0x1234, check=241)),
                                   (6, dict(emit_valid=1, label=3, payload=0x5678, check=29))])
        self.assertEqual(sent[2][0], 46)  # cancelled fragment and reset on pending packet
        self.assertEqual([(n, d["label"]) for n, d in sent[2:18]],
                         [(46+i, 15-i) for i in range(16)])
        self.assertTrue({(tag, 1 << i) for i in range(16) for tag in range(16)} <=
                        {(d["label"], d["payload"]) for _, d in sent})
        for before, after in zip(rows, rows[1:]):
            self.assertEqual(before["expect"], after["before"])

    def test_faults_and_edits(self):
        builds = self.report["builds"]
        self.assertEqual(len(builds), 9)
        good = [r["expect"] for r in oracle.rows()]
        for fault, count, signal, value in (("old", 1115, "payload", 0x1203), ("poly", 1118, "check", 18)):
            wrong = [r["expect"] for r in oracle.rows(fault)]
            errors = [i for i, (a, b) in enumerate(zip(good, wrong, strict=True)) if a != b]
            self.assertEqual((len(errors), errors[0], wrong[3][signal]), (count, 3, value))
            for version in FORMATS:
                message = builds[f"{version}/{fault}"]["native"]
                self.assertIn(f"E_MISMATCH: sample 4 phase=after signal={signal} "
                              f"expected={good[3][signal]} actual={value}", message)
        for version, formats in FORMATS.items():
            self.assertEqual(builds[version+"/good"]["native"], "ok")
            for case in ("good", *EDITS):
                before = builds["default/"+case]["sha256"]
                after = builds[version+"/"+case]["sha256"]
                expected = set() if case == "old" or version == "default" else {"map", *formats}
                self.assertEqual({k for k in before if before[k] != after[k]}, expected)

    def test_coverage(self):
        reports = self.report["hardware"]
        self.assertEqual(len(reports), 18)
        for case in ("good", *EDITS):
            expected = sha256(trace(None if case == "good" else case).encode()).hexdigest()
            for version, formats in FORMATS.items():
                for fmt in formats:
                    report = reports[f"{version}/{case}/{fmt}"]
                    self.assertEqual(report["trace"], expected)
                    if case != "good":
                        self.assertNotIn("pins", report)
                        continue
                    self.assertEqual(report["pins"], expected)
                    blocks = int(version != "default")
                    self.assertEqual(report["mapped"].get("SB_RAM40_4K", 0), blocks)
                    self.assertEqual(report["packed"].get("ICESTORM_RAM", 0), blocks)
                    self.assertEqual(sum(v for k, v in report["mapped"].items() if k.startswith("SB_DFF")),
                                     report["ff"])
                    self.assertEqual(report["packed"]["SB_IO"], 46)
                    self.assertGreaterEqual(report["MHz"], 25)
                    for bus, width in (("payload", 16), ("check", 8)):
                        paths = report["paths"][bus]
                        self.assertEqual((paths["launch_ff"], paths["ram_bits"]),
                                         (8, 16) if blocks else (16, 0))
                        self.assertGreaterEqual(paths["data_pins"], width)
                        self.assertEqual(len(paths["max_delay_ns"]), width)
                        self.assertGreater(min(paths["max_delay_ns"]), 0)

    def test_lut_support(self):
        # I0 = data, I1 = noise, I2 = second data. Only I0 ^ I2 is observable.
        cell = dict(connections=dict(I0=[1], I1=[2], I2=[3], I3=[], LO=[], COUT=[]),
                    parameters=dict(LUT_INIT="0101101001011010"))
        self.assertEqual(support(cell), {"I0": 1, "I2": 3})
        cell["connections"]["I1"] = [1]
        with self.assertRaisesRegex(ValueError, "tied pins"):
            support(cell)
