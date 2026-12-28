"""Offline checks for the independent stimulus and fault set."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .sim import mutate, vectors, verify


class ProductSimulation(unittest.TestCase):
    def test_exhaustive_inputs_and_response_alignment(self):
        for signed in (False, True):
            rows = [bytes.fromhex("0"+line.strip()) for line in vectors(signed)]
            self.assertEqual(len(rows), 65543)
            self.assertEqual([i+1 for i, row in enumerate(rows) if row[0] == 1], [1, 5])
            self.assertEqual([i+1 for i, row in enumerate(rows) if row[0] == 2], [3])
            # The short pulse must exercise a live result and preserve a pending one.
            self.assertNotEqual(rows[2][5:], b"\0\0")
            self.assertNotEqual(rows[3][5:], b"\0\0")
            self.assertEqual(rows[3][1:3], bytes([3, 5]))
            self.assertEqual(rows[4][5:], b"\0\0")
            self.assertEqual(rows[5][5:], b"\0\0")
            for previous, current in zip(rows, rows[1:]):
                self.assertEqual(previous[5:], current[3:5])
            for pair, (sample, visible) in enumerate(zip(rows[5:-2], rows[6:-1], strict=True)):
                self.assertEqual(sample[:3], pair.to_bytes(3, "big"))
                a = int.from_bytes(sample[1:2], "big", signed=signed)
                b = int.from_bytes(sample[2:3], "big", signed=signed)
                self.assertEqual(visible[5:], (a*b).to_bytes(2, "big", signed=signed))
            self.assertEqual(rows[-1][5:], b"\0\0")

    def test_faults_keep_original_and_select_real_pins(self):
        cells = {
            "m": dict(type="SB_MAC16", parameters=dict(A_SIGNED="0001", B_SIGNED="0001"),
                      connections=dict(A=list(range(16)), O=list(range(100, 132)))),
            "input": dict(type="SB_DFFSR", connections=dict(D=[17], R=[33])),
            "capture": dict(type="SB_DFFSR", connections=dict(D=[115], R=[33])),
        }
        old = deepcopy(cells)
        self.assertEqual(mutate(cells, "swap_a")["m"]["connections"]["A"][:3], [1, 0, 2])
        self.assertEqual(mutate(cells, "drop_high")["capture"]["connections"]["D"], ["0"])
        without_reset = mutate(cells, "lost_reset")
        self.assertEqual(without_reset["capture"]["connections"]["R"], ["0"])
        self.assertEqual(without_reset["input"], cells["input"])
        self.assertEqual(mutate(cells, "async_reset")["input"]["type"], "SB_DFFR")
        self.assertEqual(mutate(cells, "flip_a_signed")["m"]["parameters"],
                         dict(A_SIGNED="0000", B_SIGNED="0001"))
        self.assertEqual(cells, old)
        with self.assertRaisesRegex(ValueError, "unknown fault"):
            mutate(cells, "wrong")

    def test_wrong_model_rejected_before_execution(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            model = root/"cells_sim.v"
            model.write_text("module SB_MAC16; endmodule\n")
            with self.assertRaisesRegex(ValueError, "unverified cell model"):
                verify(root, False, model)
            self.assertFalse((root/"sim").exists())
