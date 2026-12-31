"""Verify the two archived runs and reconstruct damaged traces without an FPGA toolchain."""

from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from experiments.stage36c import CASES, SOCKET, commands, compare
from .__main__ import HERE, RAW, REF, flip, isolate


def digest(text):
    return sha256(text.encode()).hexdigest()


def replay(writes, corrupt):
    cells = [int(row, 16) for row in (SOCKET/"data.hex").read_text().splitlines()]
    if corrupt:
        cells[173] ^= 1 << 11
    rows, q = [], None
    for index, pins in enumerate(commands(), 1):
        if q is not None:
            rows.append(f"{index} P {q:016b}")
        if pins["rst"]:
            q = 0
        else:
            mask = pins["mask"] if writes == "mask" else 0xffff
            if pins["we"]:
                a = pins["waddr"]
                cells[a] = (cells[a] & ~mask) | (pins["wdata"] & mask)
            if pins["re"]:
                q = cells[pins["raddr"]]
        rows.append(f"{index} S {q:016b}")
    return "\n".join([*rows, f"END {index}", ""])


class Matrix(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ref = json.loads((REF/"results.json").read_bytes())
        cls.report = json.loads((HERE/"results.json").read_bytes())
        cls.cases = cls.report["cases"]

    def test_reference_and_controls(self):
        inputs = self.report["inputs"]
        self.assertNotEqual(inputs["xumi"], inputs["candidate"])
        original = self.ref | {"inputs": self.ref["inputs"] | {"xumi": inputs["xumi"]}}
        self.assertEqual(inputs["reference"], digest(json.dumps(original, sort_keys=True, indent=2)+"\n"))
        for k, v in original["inputs"].items():
            if k != "control.sv":
                self.assertEqual(inputs[k], v)
        self.assertEqual(set(self.cases), {"-".join(c) for c in CASES})
        self.assertEqual(sum(r.get("init_bits", 0) == 4096 for r in self.cases.values()), 10)
        for label, case in self.cases.items():
            base = original["cases"][label]
            self.assertEqual(case.get("init_bits", 0), case["cells"].get("SB_RAM40_4K", 0)*4096)
            if label not in ("new-whole-rtlil", "new-mask-rtlil"):
                self.assertEqual({k: case[k] for k in base}, base)
                continue
            self.assertEqual(case["simulation"], base["simulation"])
            self.assertEqual(base["flops"], 4112)
            ff, lut = (123, 127) if "mask" in label else (78, 67)
            self.assertEqual((case["flops"], case["cells"]["SB_LUT4"]), (ff, lut))
            for name, value in base["sha256"].items():
                self.assertEqual(case["sha256"][name] != value, name in ("source", "mapped.v"))

    def test_port_and_trace(self):
        for mode, writes, fmt in CASES:
            if fmt != "rtlil":
                continue
            case = self.cases[f"{mode}-{writes}-{fmt}"]
            for version in ("baseline", "word"):
                info = case[version]
                trial = version == "word" and mode == "new"
                self.assertEqual(info["read_flops"], [1, 1, 16, 16, 16, 16] if trial else [16])
                self.assertEqual(info["wires"], 27 if trial else 21 if mode == "new" else 15)
                self.assertEqual(info["cells_by_token"], {"cells": 6 if trial else 4,
                                 "read_"+mode: 11 if trial else 8 if mode == "new" else 2})
                self.assertEqual(info["sha256"]["raw.txt"], case["sha256"]["pins.txt"])
                self.assertEqual(info["sha256"]["raw.ys"], digest(RAW+"\n"))
                self.assertFalse(info["direct"]["sync"])
                self.assertEqual(info["direct"], info["early"])
                coarse = info["coarse"]
                self.assertEqual(coarse["sync"], mode == "old" or trial)
                self.assertEqual(coarse["enable"], "re" if mode == "old" else "1")
                self.assertEqual(coarse["q_direct"], mode == "old")
                self.assertEqual(coarse["write_enables"], 16 if writes == "mask" else 1)
                if trial:
                    self.assertEqual(info["direct"]["fanout"], ["$sdff.D"])
                    self.assertEqual(coarse["fanout"], ["$and.A", "$mux.A"])

    def test_fault_propagation_through_mask_and_hold(self):
        for writes in ("mask", "whole"):
            case = self.cases[f"new-{writes}-rtlil"]
            fault = case["fault"]
            valid, broken = replay(writes, False), replay(writes, True)
            self.assertEqual(case["sha256"]["pins.txt"], digest(valid))
            self.assertEqual(fault["pins"], digest(broken))
            self.assertEqual([fault[k] for k in ("address", "bit", "cycle", "side", "expected", "observed")],
                             [173, 11, 175, "S", 0x45bc, 0x4dbc])
            delta = [a.rsplit(" ", 1)[0] for a, b in zip(valid.splitlines(), broken.splitlines(), strict=True)
                     if a != b]
            later = ["404 S", "405 P", "405 S", "406 P", "861 S", "862 P"] if writes == "mask" else []
            self.assertEqual(delta, ["175 S", "176 P", *later])
            with self.assertRaisesRegex(ValueError, "175 S"):
                compare(broken, "new", writes)
            with self.assertRaisesRegex(ValueError, "258 S"):
                compare(valid, "old", writes)
        with self.assertRaisesRegex(ValueError, "physical image"):
            flip(".INIT_A(256'h0)")

    def test_reject_unrelated_mapping_edit(self):
        with tempfile.TemporaryDirectory() as root:
            a, b = [Path(root)/d for d in ("baseline", "new-whole-rtlil")]
            for i, path in enumerate((a, b)):
                path.mkdir()
                for name in ("Ram.xum", "data.hex", "tests.jsonl", "stimulus.txt"):
                    (path/name).touch()
                (path/"source").write_text(str(i))
                maps = dict(rtlil=i, gates=i)
                m = dict(outputs=maps, definitions=dict(Ram=dict(netlists=maps)))
                (path/"netmap.json").write_text(json.dumps(m))
            with self.assertRaisesRegex(ValueError, "outside RTLIL"):
                isolate(a, b, True)
