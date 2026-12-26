"""Exercise the trace, control wiring and state checks without EDA tools."""
import unittest

from ..replay import stimulus, verify_trace
from .hardware import check_pair, structure
from .oracle import INPUTS, OUTPUTS, vectors


class Observations(unittest.TestCase):
    def test_input_order_and_initial_reset(self):
        rows = list(vectors("Pe", quick=True))
        lines = stimulus("Pe", rows, INPUTS["Pe"], OUTPUTS["Pe"]).splitlines()
        self.assertEqual(len(lines), len(rows))
        self.assertEqual(lines[0], "001" + "11111110" + "00000011" + f"{11:032b}")
        rows[0]["inputs"]["rst_n"] = 1
        with self.assertRaises(ValueError):
            stimulus("Pe", rows, INPUTS["Pe"], OUTPUTS["Pe"])

    def test_unknown_or_incomplete_after_first_fault_fails(self):
        rows = list(vectors("Pe", quick=True))[:2]
        trace = f"1 {1 << 40:048b}\n2 {0:048b}\nDONE\n"
        fault = (1, "act_out", 0, 1)
        self.assertEqual(verify_trace("Pe", rows, trace, OUTPUTS["Pe"], fault)["first_difference"], fault)
        for bad in [trace[:-5], trace.replace("2 ", "3 "), trace.replace("2 0", "2 x"),
                    trace.replace("2 0", "2 "), trace.replace("1 ", "1 1")]:
            with self.assertRaises(ValueError):
                verify_trace("Pe", rows, bad, OUTPUTS["Pe"], fault)
        with self.assertRaisesRegex(ValueError, "first difference"):
            verify_trace("Pe", rows, trace, OUTPUTS["Pe"], (2, "act_out", 0, 1))
        with self.assertRaisesRegex(ValueError, "first difference"):
            verify_trace("Pe", rows, trace, OUTPUTS["Pe"])


def ports(top):
    result, offset = {}, 2
    for direction, widths in (("input", INPUTS[top]), ("output", OUTPUTS[top])):
        for name, width in widths.items():
            result[name] = dict(direction=direction, bits=list(range(offset, offset + width)))
            offset += width
    return result


class Wiring(unittest.TestCase):
    def test_physical_reset_and_register_bits(self):
        pins = ports("Pe")
        cells = {"mul": dict(type="Mul8")}
        for output in OUTPUTS["Pe"]:
            cells[output] = dict(type="$adff", parameters=dict(CLK_POLARITY="1",
                                 ARST_POLARITY="0", ARST_VALUE="0"),
                                 connections=dict(CLK=[2], ARST=[3], Q=pins[output]["bits"]))
        modules = dict(Pe=dict(ports=pins, cells=cells), Mul8=dict(cells={}))
        self.assertEqual(structure("Pe", modules)["state_bits"], 48)
        self.assertEqual(structure("Pe", modules, "rtlil")["state_bits"], 48)
        with self.assertRaisesRegex(ValueError, "multi-bit gate pin"):
            structure("Pe", modules, "gates")
        narrow = dict(type="$_DFF_PN0_", connections=dict(C=[2], R=[3], Q=[9]))
        modules["Pe"]["cells"] = {"mul": cells["mul"], "q": narrow}
        with self.assertRaisesRegex(ValueError, "wrong register type"):
            structure("Pe", modules, "rtlil")
        narrow["type"] = "$adff"
        with self.assertRaisesRegex(ValueError, "wrong register type"):
            structure("Pe", modules, "gates")
        modules["Pe"]["cells"] = cells
        register = cells["dbg_weight"]
        register["connections"]["ARST"] = [4]
        with self.assertRaisesRegex(ValueError, "reset"):
            structure("Pe", modules)
        register["connections"]["ARST"] = [3]
        register["connections"]["Q"] = pins["act_out"]["bits"]
        with self.assertRaisesRegex(ValueError, "48 independent"):
            structure("Pe", modules)

    def test_row_neighbour_cannot_bypass_left_register(self):
        pins = ports("PeRow")
        cells = {}
        for i, name in enumerate(("left", "right")):
            sources = ("clk", "rst_n", f"load{i}", "weight_in",
                       "act_out0" if i else "act_in", f"psum{i}",
                       f"act_out{i}", f"psum_out{i}", f"dbg_weight{i}")
            cells[name] = dict(connections={p: pins[key]["bits"] for p, key in
                               zip(INPUTS["Pe"] | OUTPUTS["Pe"], sources, strict=True)})
        module = dict(ports=pins, cells=cells)
        check_pair("PeRow", module, None)
        cells["right"]["connections"]["act_in"] = pins["act_in"]["bits"]
        with self.assertRaisesRegex(ValueError, "PeRow.right.act_in"):
            check_pair("PeRow", module, None)
