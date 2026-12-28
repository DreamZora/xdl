"""Recheck the native catalog against the address oracle and archived costs."""
from pathlib import Path
import unittest

from ..stage78lang.replay import fingerprint
from ..stage80select import Case
from ..stage80select.checked import verify_units
from ..stage80select.parameterized import ALL, LIBRARY
from . import CODING, HERE, REFERENCE, audit, read


class Native(unittest.TestCase):
    def test_cases_and_address_completions(self):
        report = read(HERE / "results.json.gz")
        self.assertEqual(audit(report), dict(cases=87, known=3692, invalid=855, orc_known=3596,
                                             hardware=344, rows=37932, unknown=34288))
        for case in ALL:
            row = report["cases"][case.key]
            vectors = [(bits, case.expect(bits)) for bits in case.inputs_text()]
            self.assertEqual(row["vectors"], fingerprint(vectors))
            self.assertEqual(row["rows"], len(vectors))
            self.assertEqual(row["interpreter"], "checked")
            self.assertEqual(row["orc"], {Case(16, 8): "E_TARGET/136", Case(16, 65): "E_TARGET/1040"}
                             .get(case, "checked"))
            if case.w != 65:
                pin = next(iter(case.outputs))
                trace = [{pin: v[:-1], "valid": v[-1]} for _, v in vectors]
                self.assertEqual(row["events"]["trace"], fingerprint(trace))

    def test_cost_against_original_std_library(self):
        original = read(LIBRARY / "results.json.gz")["original"]
        cases = read(HERE / "results.json.gz")["cases"]
        self.assertEqual(sum(r["events"]["lost"].get("valid", {}).get("bits", 0)
                             for r in original.values() if "events" in r), 19146)
        for fmt in ("sv", "v", "rtlil", "gates"):
            smaller = shorter = 0
            for key, row in cases.items():
                if "hardware" not in row:
                    continue
                cost = row["hardware"][fmt]["cost"]
                base = original[key]["hardware"][fmt]["cost"]
                self.assertEqual(cost["flops"], 0)
                for field in ("depth", "combinational"):
                    self.assertLessEqual(cost[field], base[field])
                smaller += cost["combinational"] < base["combinational"]
                shorter += cost["depth"] < base["depth"]
            self.assertEqual((smaller, shorter), (74, 20) if fmt == "gates" else (60, 39))

    def test_missing_case_wrong_import_and_changed_hardware(self):
        for field in ("case", "source", "hardware"):
            report = read(HERE / "results.json.gz")
            key = "Decode-3"
            row = report["cases"][key]
            if field == "case":
                report["cases"].pop(key)
            elif field == "source":
                row["source"] = read(REFERENCE)["cases"][key]["source"]
            else:
                row["hardware"]["v"]["cost"]["depth"] += 1
            with self.subTest(field=field), self.assertRaises(ValueError):
                audit(report)

    def test_private_instance_must_use_native_identity_and_shared_file(self):
        compiler = Path("/kit/xdl")
        child = dict(module="native$coding$$XMux", parameters=dict(N=3, W=2),
                     source="/kit/stdlib/std/XMux.xdl", instances={"check": {"definition": "helper"}})
        helper = dict(module="native$coding$$XIndexValid", parameters=dict(N=3),
                      source="/kit/stdlib/std/XIndexValid.xdl")

        def check(unit):
            verify_units({"helper": unit}, child, Case(3, 2), compiler, None, CODING,
                         {"check": ("XIndexValid", dict(N=3))})

        check(helper)
        for change in (dict(module="std$coding$$XIndexValid"), dict(parameters=dict(N=4)),
                       dict(source="/kit/stdlib/native/XIndexValid.xdl")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                check(dict(helper, **change))
