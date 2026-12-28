"""Recompute the independent oracle and check that the frozen evidence covers it."""
import json
import unittest

from ..stage78lang.replay import digest, fingerprint
from . import CASES, HERE, Case, compare
from .faults import SOURCES


class Selection(unittest.TestCase):
    def test_direction_and_valid(self):
        mux = Case(3, 2)
        self.assertEqual([mux.expect("110010"+idx) for idx in ("00", "01", "10", "11", "0x", "x0", "1x")],
                         ["101", "001", "111", "000", "x01", "1x1", "xxx"])
        self.assertEqual(mux.expect("xxxx1000"), "101")
        self.assertEqual(mux.expect("xxxxxx11"), "000")
        self.assertEqual(Case(3).expect("0x"), "0xx1")
        self.assertEqual(Case(3).expect("1x"), "x00x")
        self.assertEqual(Case(1).expect("1"), "00")
        self.assertEqual(Case(4).expect("xx"), "xxxx1")

    def test_conservative_is_not_arbitrary(self):
        case = Case(3)
        row = [("0x", "0xx1")]
        self.assertEqual(compare(case, row, [dict(one_hot="0xx", valid="x")])["valid"]["bits"], 1)
        for mask, flag in [("0x1", "1"), ("0xx", "0"), ("0xx", "z"), ("1xx", "1")]:
            with self.assertRaises(ValueError):
                compare(case, row, [dict(one_hot=mask, valid=flag)])
        with self.assertRaises(ValueError):
            compare(case, [("00", "0011")], [dict(one_hot="0x1", valid="1")])

    def test_evidence(self):
        report = json.loads((HERE/"results.json").read_bytes())
        build = json.loads((HERE.parent/"stage83build/rc2/results.json").read_bytes())["builds"][0]
        for key, expected in (("compiler", build["programs"]["static"]), ("orc", build["programs"]["orc"]),
                              ("revision", build["package"]["commit"])):
            self.assertEqual(report["identity"][key], expected)
        self.assertEqual(len(report["errors"]), 5)
        self.assertEqual(set(report["faults"]), {name+"/"+issue for name in SOURCES
                                                for issue in ("reverse", "invalid")})
        self.assertEqual(set(report["cases"]), {case.key for case in CASES})
        for case in CASES:
            row = report["cases"][case.key]
            vectors = [(bits, case.expect(bits)) for bits in case.inputs_text()]
            self.assertEqual(len(vectors), len(set(vectors)))
            self.assertEqual(row["source"], digest(SOURCES[case.name]))
            self.assertEqual(row["vectors"], fingerprint(vectors))
            self.assertEqual(row["known"], sum("x" not in bits for bits, _ in vectors))
            self.assertEqual(row["invalid"], sum("x" not in b and w[-1] == "0" for b, w in vectors))
            self.assertEqual(row["rows"], len(vectors))
            self.assertEqual(row["interpreter"], "checked")
            self.assertEqual(row["orc"], {(16, 8): "E_TARGET/136", (16, 65): "E_TARGET/1040"}
                             .get((case.n, case.w), "checked"))
            if case.w == 65:
                self.assertNotIn("hardware", row)
                continue
            self.assertEqual(row["events"]["source"], digest(HERE/("Cold"+case.name+".xdl")))
            self.assertEqual(set(row["hardware"]), {"sv", "v", "rtlil", "gates"})
            for fmt, result in row["hardware"].items():
                self.assertEqual(result["cost"]["flops"], 0)
                if fmt != "gates":
                    self.assertEqual(result["pre"]["trace"], row["events"]["trace"])
                for phase in ("pre", "post"):
                    self.assertLessEqual(result[phase]["lost"].keys(), {"valid"})
        self.assertEqual(report["cases"]["Select-3x2"]["events"]["lost"]["valid"]["bits"], 1458)
        self.assertEqual(report["cases"]["Decode-3"]["events"]["lost"]["valid"]["bits"], 2)

    def test_guard_comparison(self):
        current = json.loads((HERE/"results.json").read_bytes())
        alternate = json.loads((HERE/"guard.json").read_bytes())
        self.assertEqual(alternate["baseline"], digest(HERE/"results.json"))
        self.assertEqual(alternate["identity"], current["identity"])
        self.assertEqual(set(alternate["cases"]), set(current["cases"])-{"Select-16x65"})
        for case in CASES:
            if case.w == 65:
                continue
            row = alternate["cases"][case.key]
            before = current["cases"][case.key]
            for name in ["vectors", "known", "rows", "invalid", "orc", "interpreter"]:
                self.assertEqual(row[name], before[name])
            self.assertEqual(row["events"]["lost"], {})
            self.assertEqual(set(row["hardware"]), set(before["hardware"]))
            want = []
            for bits in case.inputs_text():
                expected = case.expect(bits)
                want.append({next(iter(case.outputs)): expected[:-1], "valid": expected[-1]})
            self.assertEqual(row["events"]["trace"], fingerprint(want))
            for fmt, replay in row["hardware"].items():
                self.assertEqual(replay["cost"]["flops"], 0)
                for phase in ("pre", "post"):
                    self.assertEqual(replay[phase]["trace"], row["events"]["trace"])
                    self.assertEqual(replay[phase]["lost"], {})
