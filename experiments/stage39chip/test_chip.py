"""Offline checks on the archived binaries, independent expected samples and pin coverage."""
import gzip
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..stage33b.__main__ import digest
from ..stage36c import SOCKET, variant
from . import CASES, HERE, compare, expected, pinout, prepare
from .__main__ import SYNTH


def log(case, flip=False):
    rows = [f"{n} {p} {value:016b}" for n, p, _, value in expected(case, flip)]
    return "\n".join([*rows, "END 5450", ""])


class Chip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = json.loads((HERE/"results.json").read_bytes())
        cls.rows = cls.archive["cases"]

    def test_same_original_netlists_as_mapping_matrix(self):
        matrix = json.loads((HERE.parent/"stage39a/results.json").read_bytes())["cases"]
        self.assertEqual(self.archive["synth"], SYNTH)
        self.assertTrue(SYNTH.startswith("read_rtlil ram.il; synth_ice40 "))
        self.assertEqual(set(self.rows), set(CASES))
        for case, row in self.rows.items():
            prior = matrix[f"new-{case}-rtlil"]
            self.assertEqual(row["mapped"], prior["cells"])
            self.assertEqual(row["sha256"]["ram.il"], prior["sha256"]["source"])
            self.assertEqual(row["sha256"]["mapped.v"], prior["sha256"]["mapped.v"])
            self.assertEqual(row["sha256"]["Ram.xum"], sha256(variant("new", case).encode()).hexdigest())
            for name in ("data.hex", "pins.pcf"):
                self.assertEqual(row["sha256"][name], digest(SOCKET/name))

    def test_rebuild_all_pin_expectations(self):
        for case, row in self.rows.items():
            trace = compare(log(case), case)
            for layer in ("interpreter", "raw", "mapped_sim", "routed_sim"):
                self.assertEqual(row[layer], trace)
            self.assertEqual(row["decoded"]["trace"], trace)
            self.assertEqual((trace["cycles"], trace["observations"]), (5450, 10899))
            cross = trace["negative_control"]
            self.assertEqual(cross["differences"], 8324)
            self.assertEqual(cross["first"]["step"], 261)
            self.assertEqual(cross["first"]["actual"], 0xca68 if case == "mask" else 0xcafe)
            fault = compare(log(case, True), case, True)
            self.assertEqual(row["flip"]["trace"], fault)
            self.assertEqual(fault["negative_control"]["differences"], 4)
            self.assertEqual(fault["negative_control"]["first"],
                             dict(step=175, phase="S", group="initial", expected=0x45bc, actual=0x4dbc))

    def test_reject_wrong_or_missing_sample(self):
        with self.assertRaisesRegex(ValueError, "partial 261 S"):
            compare(log("whole"), "mask")
        with self.assertRaisesRegex(ValueError, "initial 175 S"):
            compare(log("mask", True), "mask")
        with self.assertRaisesRegex(ValueError, "missing sample"):
            compare(log("whole").split("END")[0], "whole")

    def test_bitstreams_and_placement(self):
        binaries = set()
        for case, row in self.rows.items():
            data = gzip.decompress((HERE/f"{case}.bin.gz").read_bytes())
            self.assertEqual(len(data), 32220)
            self.assertEqual(sha256(data).hexdigest(), row["decoded"]["sha256"]["ram.bin"])
            self.assertEqual(row["mapped"]["SB_RAM40_4K"], 1)
            self.assertEqual(row["routed"]["ICESTORM_RAM"], 1)
            self.assertEqual(row["routed"]["SB_IO"], 68)
            self.assertEqual(row["init_bits"], 4096)
            self.assertGreaterEqual(row["fmax_MHz"]["achieved"], 25)
            self.assertEqual(row["fmax_MHz"]["constraint"], 25)
            with TemporaryDirectory() as temp:
                work = Path(temp)/case
                prepare(work, case)
                for stage in ("decoded", "flip"):
                    self.assertEqual(row[stage]["site"], row["site"])
                    self.assertEqual(row[stage]["pins"], 68 if case == "mask" else 52)
                    binaries.add(row[stage]["sha256"]["ram.bin"])
                    for name in ("stimulus.txt", "bench.sv"):
                        self.assertEqual(digest(work/name), row[stage]["sha256"][name])
        self.assertEqual(len(binaries), 4)

    def test_only_unused_mask_inputs_can_be_omitted(self):
        with TemporaryDirectory() as temp:
            work = Path(temp)/"whole"
            prepare(work, "whole")
            pins = []
            for line in (work/"pins.pcf").read_text().splitlines():
                _, name, number = line.split()
                if not name.startswith("mask["):
                    pins.append(("output" if name.startswith("q[") else "input")+f" pin_{number}")
            self.assertEqual(pinout(work, ", ".join(pins), "whole"), 52)
            for ports, case in [(pins[:-1], "whole"), (pins, "mask"), (pins+["input pin_48"], "whole")]:
                with self.assertRaisesRegex(ValueError, "wrong decoded pins"):
                    pinout(work, ", ".join(ports), case)
