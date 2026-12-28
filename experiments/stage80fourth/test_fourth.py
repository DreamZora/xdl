"""Recompute both stages of the paired comparison offline."""
import gzip
import json
import unittest

from ..stage78lang.replay import digest, fingerprint
from ..stage80select import compare, unpack
from ..stage80select.checked import LIBRARY
from . import Edit, HERE, ORDER, STAGES
from .__main__ import edits, fault_message


def split(case, expected):
    result = {}
    for pin, width in case.outputs.items():
        result[pin], expected = expected[:width], expected[width:]
    if expected:
        raise ValueError("extra output bits")
    return result


class Fourth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE/"results.json").read_bytes())
        cls.cases = cls.report["cases"]

    def test_frozen(self):
        frozen = json.loads(gzip.decompress((LIBRARY/"dual/results.json.gz").read_bytes()))
        for name in ("identity", "tools", "library"):
            self.assertEqual(self.report[name], frozen[name])
        for name, sha in frozen["library"].items():
            path = LIBRARY/("dual" if name == "IndexValid.xdl" else "checked")/name
            self.assertEqual(digest(path), sha)
        self.assertEqual(self.report["task"], digest(HERE/"TASK.md"))
        self.assertEqual(set(self.cases), {f"{stage}/{name}/{style}" for stage in STAGES
                                          for name, style in ORDER})
        for key, result in self.cases.items():
            stage, name, style = key.split("/")
            path = HERE/stage/style/(name+".xdl")
            self.assertEqual(result["source"], digest(path))
            self.assertEqual(result["changes"], edits(path))

    def test_every_format_and_engine(self):
        for stage, cases in STAGES.items():
            for case in cases:
                rows = [(bits, case.expect(bits)) for bits in case.inputs_text()]
                self.assertEqual(len(set(rows)), len(rows))
                trace = fingerprint([split(case, want) for _, want in rows])
                known = [dict(inputs=unpack(case.inputs, bits), expect=unpack(case.outputs, want))
                         for bits, want in rows if "x" not in bits]
                expected = [dict(sample=i, before=None, after=r["expect"])
                            for i, r in enumerate(known, 1)]
                for style in ("explicit", "library"):
                    key = f"{stage}/{case.name}/{style}"
                    row = self.cases[key]
                    self.assertEqual(row["vectors"], fingerprint(rows))
                    self.assertEqual(row["rows"], len(rows))
                    self.assertEqual(row["known"], len(known))
                    self.assertEqual(row["invalid"], sum(not r["expect"]["valid"] for r in known))
                    self.assertEqual(row["events"], trace)
                    for engine in ("interpreter", "orc"):
                        result = dict(trace=fingerprint(expected))
                        if stage == "first":
                            path = HERE/stage/style/(case.name+".xdl")
                            result.update(injected=fault_message(case, path, known), restored=len(known))
                        self.assertEqual(row[engine], result, (key, engine))
                    self.assertEqual(set(row["hardware"]), {"sv", "v", "rtlil", "gates"})
                    for fmt, hw in row["hardware"].items():
                        for phase in ("pre", "post"):
                            self.assertEqual(hw[phase], dict(trace=trace, lost={}), (key, fmt, phase))

    def test_costs(self):
        # Combined archive observations, not a general bound on future tools.
        for key, (cells, depth, definitions, nodes, widest) in {
            "start/Select/explicit": (17, 2, 1, 24, 15),
            "start/Select/library": (17, 2, 4, 136, 20),
            "start/Decode/explicit": (19, 4, 1, 31, 5),
            "start/Decode/library": (13, 3, 5, 159, 67),
            "first/Select/explicit": (28, 3, 1, 39, 25),
            "first/Select/library": (38, 3, 4, 148, 30),
            "first/Decode/explicit": (33, 4, 1, 54, 9),
            "first/Decode/library": (26, 4, 5, 171, 68),
        }.items():
            row = self.cases[key]
            self.assertEqual(row["ir"], dict(definitions=definitions, nodes=nodes, widest=widest))
            for hw in row["hardware"].values():
                self.assertEqual(hw["cost"], dict(combinational=cells, depth=depth, flops=0))
            self.assertEqual(sum(row["gate_types"].values()), cells)
        for style, muxes in (("explicit", 25), ("library", 35)):
            self.assertEqual(self.cases["first/Select/"+style]["gate_types"],
                             {"$_MUX_": muxes, "$_OR_": 1, "$_AND_": 1, "$_NOT_": 1})

    def test_first_extra_x_and_false_definite(self):
        case = Edit(9)
        bits = "0xx1"+"x01"  # 1, 3, 5, 7 are all legal.
        want = case.expect(bits)
        self.assertEqual(want, "0x0x0x0x0"+"1"+"x01")
        observed = split(case, want)
        observed["valid"] = "x"
        self.assertEqual(compare(case, [(bits, want)], [observed]),
                         {"valid": dict(rows=1, bits=1, first=[bits, "1", "x"])})
        for pin, wrong in (("valid", "0"), ("one_hot", "000000000"), ("echo", "001")):
            with self.assertRaises(ValueError):
                compare(case, [(bits, want)], [dict(split(case, want), **{pin: wrong})])
