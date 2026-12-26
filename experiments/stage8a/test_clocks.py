"""Structure checks must catch plausible defects before serializing a report."""
import unittest

from ..stage6b.cases import CASES
from .clocks_check import check_clock


def bridge():
    # Local net numbers have no relation to compiler IDs.
    def flop(kind, clk, rst, d, q):
        return dict(type=kind, connections=dict(C=[clk], R=[rst], D=[d], Q=[q]))

    case = next(c for c in CASES if c.name == "level")
    ports = {pin: dict(direction="input" if pin in case.inputs else "output", bits=[i])
             for i, pin in enumerate(case.inputs + case.outputs, start=2)}
    cells = dict(source=flop("$_SDFF_PP0_", 2, 4, 6, 7),
                 first=flop("$_DFF_NN1_", 3, 5, "0", 9),
                 second=flop("$_DFF_NN1_", 3, 5, 9, 10),
                 meta=flop("$_DFF_NP0_", 3, 10, 7, 11),
                 sampled=flop("$_DFF_NP0_", 3, 10, 11, 8))
    names = dict(release=dict(bits=[9, 10], attributes={"ASYNC_REG": "TRUE"}),
                 data=dict(bits=[11, 8], attributes={"ASYNC_REG": "TRUE"}))
    return case, dict(ports=ports, cells=cells, netnames=names)


class ClockShape(unittest.TestCase):
    def test_raw_and_mapped(self):
        case, module = bridge()
        self.assertEqual(check_clock(case, {case.top: module}, "gates"), 5)
        self.assertEqual(check_clock(case, {case.top: module}, "rtlil", mapped=True), 5)

    def test_word_release(self):
        case, module = bridge()
        cells = module["cells"]
        del cells["first"], cells["second"]
        cells["release"] = dict(type="$adff", parameters=dict(CLK_POLARITY="0", ARST_POLARITY="0",
                                                             ARST_VALUE="11"),
                                connections=dict(CLK=[3], ARST=[5], D=["0", 9], Q=[9, 10]))
        for name in ("meta", "sampled", "source"):
            pins = cells[name]["connections"]
            rst, edge = ("SRST", "1") if name == "source" else ("ARST", "0")
            params = {"CLK_POLARITY": edge, rst+"_POLARITY": "1", rst+"_VALUE": "0"}
            cells[name] = dict(type="$sdff" if name == "source" else "$adff", parameters=params,
                               connections=dict(CLK=pins["C"], D=pins["D"], Q=pins["Q"], **{rst: pins["R"]}))
        self.assertEqual(check_clock(case, {case.top: module}, "rtlil"), 5)
        cells["release"]["parameters"]["ARST_VALUE"] = "10"
        with self.assertRaisesRegex(ValueError, "polarity"):
            check_clock(case, {case.top: module}, "rtlil")

    def test_bad_reset_polarity(self):
        case, module = bridge()
        module["cells"]["meta"]["type"] = "$_DFF_NN0_"
        with self.assertRaisesRegex(ValueError, "polarity"):
            check_clock(case, {case.top: module}, "gates")

    def test_bad_chain(self):
        case, module = bridge()
        module["cells"]["meta"]["connections"]["R"] = [9]
        with self.assertRaisesRegex(ValueError, "wrong release"):
            check_clock(case, {case.top: module}, "gates")

    def test_marked_wrong_bits_even_if_count_matches(self):
        case, module = bridge()
        module["netnames"]["data"]["bits"][0] = 7
        with self.assertRaisesRegex(ValueError, "ASYNC_REG"):
            check_clock(case, {case.top: module}, "gates", mapped=True)


if __name__ == "__main__":
    unittest.main()
