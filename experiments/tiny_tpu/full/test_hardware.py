"""Keep structure checks independent of any local EDA installation."""
from copy import deepcopy
import unittest

from .hardware import check_array, check_state


def array_fixture():
    # Assign identities by walking each row and column, with all boundary
    # inputs in disjoint ranges. A lane is a list of Yosys bit identities.
    wires = dict(clk=[2], rst_n=[3], load_weight=[4], weight_col=list(range(10, 42)),
                 act_west=list(range(50, 82)), dbg_weight=[], dbg_act=[], dbg_psum=[])
    select = [90, 91, 92, 93]
    cells = {}
    north = [["0"]*32 for _ in range(4)]
    for c in range(4):
        pins = dict(A=[90+c], B=[4], Y=[100+c])
        cells[f"load{c}"] = dict(type="$and", connections=pins)
    for r in range(4):
        west = wires["act_west"][r*8:r*8+8]
        for c in range(4):
            base = 200 + 100*r + 500*c
            w = list(range(base, base+8))
            x = list(range(base+8, base+16))
            y = list(range(base+16, base+48))
            pins = dict(clk=[2], rst_n=[3], load_weight=[100+c], weight_in=wires["weight_col"][8*r:8*r+8],
                        act_in=west, psum_in=north[c], dbg_weight=w, act_out=x, psum_out=y)
            cells[f"pe{r}{c}"] = dict(type="Pe", connections=pins)
            west, north[c] = x, y
            wires["dbg_weight"].extend(w)
            wires["dbg_act"].extend(x)
            wires["dbg_psum"].extend(y)
    wires["psum_south"] = sum(north, [])
    return dict(ports={k: dict(bits=v) for k, v in wires.items()}, cells=cells,
                netnames={"load_col_oh": dict(bits=select)})


class PhysicalChecks(unittest.TestCase):
    def test_wrong_neighbours_and_boundary(self):
        module = array_fixture()
        check_array(module)
        for cell, port, other in [("pe02", "load_weight", "pe01"), ("pe30", "weight_in", "pe00"),
                                  ("pe12", "psum_in", "pe13"), ("pe11", "act_in", "pe13"),
                                  ("pe02", "psum_in", "pe12"), ("pe32", "dbg_weight", "pe00")]:
            bad = deepcopy(module)
            pins = bad["cells"][cell]["connections"]
            pins[port] = bad["cells"][other]["connections"][port]
            with self.assertRaisesRegex(ValueError, cell + "." + port):
                check_array(bad)
        module["ports"]["psum_south"]["bits"].reverse()
        with self.assertRaisesRegex(ValueError, "south boundary"):
            check_array(module)

    def test_result_register_order(self):
        regs = {f"c{i//4}{i%4}": dict(bits=list(range(10+32*i, 42+32*i))) for i in range(16)}
        cells = {name: dict(type="$adff", parameters=dict(CLK_POLARITY="1", ARST_POLARITY="0",
                            ARST_VALUE="0"), connections=dict(CLK=[2], ARST=[3], Q=s["bits"]))
                 for name, s in regs.items()}
        output = list(range(10, 522))
        ports = dict(clk=dict(bits=[2]), rst_n=dict(bits=[3]), c_buf=dict(bits=output))
        module = dict(ports=ports, netnames=regs, cells=cells)
        self.assertEqual(check_state("Result4", module, "rtlil"), 512)
        # Both sign-extension bits always agree for a sum of four INT8 products.
        output[24], output[25] = output[25], output[24]
        with self.assertRaisesRegex(ValueError, "bit order"):
            check_state("Result4", module, "rtlil")

    def test_selector_reset_and_polarity(self):
        module = array_fixture()
        params = dict(CLK_POLARITY="1", ARST_POLARITY="0", ARST_VALUE="0001")
        pins = dict(CLK=[2], ARST=[3], Q=[90, 91, 92, 93])
        module["cells"]["select"] = dict(type="$adff", parameters=params, connections=pins)
        self.assertEqual(check_state("Array4", module, "rtlil"), 4)
        params["ARST_VALUE"] = "0010"
        with self.assertRaisesRegex(ValueError, "column zero"):
            check_state("Array4", module, "rtlil")
        params["ARST_VALUE"] = "0001"
        params["ARST_POLARITY"] = "1"
        with self.assertRaisesRegex(ValueError, "polarity"):
            check_state("Array4", module, "rtlil")
        params["ARST_POLARITY"] = "0"
        pins["CLK"] = [4]
        with self.assertRaisesRegex(ValueError, "clock or reset"):
            check_state("Array4", module, "rtlil")
