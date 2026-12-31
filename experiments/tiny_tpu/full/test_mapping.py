"""A valid signal name alone cannot identify the intended PE or driver."""
import unittest

from .mapping import check_call, check_update, connections


def span(line, text, word):
    column = text.index(word) + 1
    return dict(line=line, column=column, end_column=column+len(word))


class MappingTests(unittest.TestCase):
    def test_boundaries_and_interior(self):
        grid = {name: pins for owner, name, _, pins in connections() if owner == "Array4"}
        self.assertEqual((len(grid), sum(map(len, grid.values()))), (16, 96))
        self.assertEqual(grid["pe00"]["psum_in"], "0")
        self.assertEqual(grid["pe20"]["act_in"], "west2")
        self.assertEqual(grid["pe32"], dict(clk="clk", rst_n="rst_n", act_in="pe31.act_out",
                                            psum_in="pe22.psum_out", load_weight="load2",
                                            weight_in="row_weight3"))

    def test_adjacent_identical_pins(self):
        src = ["inst pe11 = Pe(act_in = pe10.act_out)", "inst pe12 = Pe(act_in = pe11.act_out)"]
        pin = dict(source=span(2, src[1], "act_in"), actual=span(2, src[1], "act_out"),
                   direction="input", references=["pe11.act_out"], sv=dict(line=5), v=dict(line=7))
        call = dict(source=span(2, src[1], "pe12"), pins=dict(act_in=pin),
                    sv=dict(line=5), v=dict(line=7))
        expected = dict(act_in="pe11.act_out")
        check_call(src, "pe12", call, expected)
        for bad in (dict(references=["pe10.act_out"]), dict(sv=dict(line=4)),
                    dict(source=span(1, src[0], "act_in"), actual=span(1, src[0], "act_out"))):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "pe12.act_in"):
                check_call(src, "pe12", dict(call, pins=dict(act_in=pin | bad)), expected)

    def test_next_cannot_point_to_other_register_or_stale_comment(self):
        src = ["next c33 = diag6 ? south3 : c33", "next c32 = diag5 ? south2 : c32"]
        update = dict(source=span(1, src[0], "?"),
                      **{k: dict(line=1) for k in ("sv", "v", "rtlil", "gates")})
        line = "c33 <= (diag6 ? south3 : c33);  // xumi:1:18"
        rtl = dict(sv=[line], v=[line])
        check_update(src, rtl, "c33", update)
        for bad in (line.replace("c33", "c32"), line.replace("1:18", "2:18")):
            with self.assertRaisesRegex(ValueError, "v c33 update"):
                check_update(src, dict(rtl, v=[bad]), "c33", update)
        with self.assertRaisesRegex(ValueError, "c33 update"):
            check_update(src[::-1], rtl, "c33", update)
