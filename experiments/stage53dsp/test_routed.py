"""Offline checks for DSP adaptation and the original/negative routed traces."""
from copy import deepcopy
from hashlib import sha256
import json
from unittest import TestCase

from xumi_tools.iceio import MODEL
from .routed import HERE, LEGACY, NATIVE, expected_differences, packed_pins, verilog_bench, vectors


def fixture(signed, dual=False):
    controls = ("NEG_TRIGGER C_REG D_REG A_REG B_REG TOP_8x8_MULT_REG BOT_8x8_MULT_REG "
                "PIPELINE_16x16_MULT_REG1 PIPELINE_16x16_MULT_REG2 "
                "TOPADDSUB_LOWERINPUT TOPADDSUB_UPPERINPUT TOPADDSUB_CARRYSELECT "
                "BOTADDSUB_LOWERINPUT BOTADDSUB_UPPERINPUT BOTADDSUB_CARRYSELECT")
    params = dict.fromkeys(controls.split(), "0")
    select = "10" if dual else "11"
    params.update(A_SIGNED=str(int(signed)), B_SIGNED=str(int(signed)), MODE_8x8=str(int(dual)),
                  BOTOUTPUT_SELECT=select, TOPOUTPUT_SELECT=select)
    buses = {"O": list(range(50, 82))}
    for pin, start in (("A", 10), ("B", 20)):
        buses[pin] = list(range(start, start+8))+[start+7 if signed and not dual else "0"]*8
    scalar = {f"{pin}_{i}": [x] if x != "0" else []
              for pin, bits in buses.items() for i, x in enumerate(bits)}
    return (dict(type="ICESTORM_DSP", parameters=params, connections=scalar,
                 port_directions={k: "output" if k.startswith("O") else "input" for k in scalar}),
            dict(type="SB_MAC16", parameters=dict(params), connections=buses))


class Routed(TestCase):
    def test_exact_packing(self):
        for signed in (False, True):
            for dual in (False, True):
                h, m = fixture(signed, dual)
                old = deepcopy(h)
                cell, ext = packed_pins(h, m)
                self.assertEqual(ext, "SIGN_EXT" if signed and not dual else "ZERO")
                self.assertEqual(h, old)
                for key in ("type", "parameters", "connections"):
                    self.assertEqual(cell[key], m[key])

    def test_mismatched_pin_and_extension(self):
        for signed, pin, value, error in ((False, "A_0", [], "missing A_0"),
                                          (True, "O_3", [], "missing O_3"),
                                          (False, "B_9", [28], "open ZERO"),
                                          (True, "A_8", [16], "SIGN_EXT")):
            h, m = fixture(signed)
            h["connections"][pin] = value
            with self.assertRaisesRegex(ValueError, error):
                packed_pins(h, m)
        h, m = fixture(False)
        m["connections"]["A"][15] = "1"
        with self.assertRaisesRegex(ValueError, "open ZERO"):
            packed_pins(h, m)
        h["parameters"]["MODE_8x8"] = "1"
        with self.assertRaisesRegex(ValueError, "parameters"):
            packed_pins(h, m)

    def test_six_routed_inputs_and_actual_differences(self):
        source = json.loads((HERE/"results.json").read_bytes())
        result = json.loads((HERE/"routed.json").read_bytes())
        self.assertEqual(result["tools"]["model"], MODEL)
        cases = result["cases"]
        self.assertEqual(set(cases), {k for k in source["cases"] if k.endswith("-41")} |
                         {"smul/dual-41/swap"})
        traces = {}
        for key, row in cases.items():
            signed = key.startswith("smul")
            swap = key.endswith("/swap")
            original = source["cases"][key.removesuffix("/swap")]
            for path in ("net.json", "routed.json"):
                self.assertEqual(row["sha256"][path], original["products"][path])
            self.assertEqual(row["sha256"]["bench.v"], sha256(verilog_bench().encode()).hexdigest())
            self.assertEqual(row["observations"], 196630)
            self.assertEqual(set(row["runs"]), {NATIVE} if swap else {NATIVE, LEGACY})
            for dialect, item in row["runs"].items():
                k = (signed, dialect, swap)
                if k not in traces:
                    inputs = "".join(vectors(signed))
                    self.assertEqual(row["sha256"]["vectors.hex"], sha256(inputs.encode()).hexdigest())
                    log = sha256()
                    count = xs = 0
                    if dialect == LEGACY or swap:
                        for line in expected_differences(inputs, signed, swap):
                            log.update((line+"\n").encode())
                            count += 1
                            xs += line.count("x")
                    log.update(b"END 65543 196630\n")
                    traces[k] = log.hexdigest(), count, xs
                self.assertEqual((item["trace"], item["differences"], item["unknown_bits"]), traces[k])
                self.assertEqual(item["status"], "mismatch" if dialect == LEGACY or swap else "match")
