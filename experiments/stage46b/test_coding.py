"""Independent arithmetic checks and offline audit of the four hardware exports."""
from hashlib import sha256
import json
import unittest

from . import select, word
from .__main__ import inventory, plans
from .runner import FAULTS, FORMATS, HERE, PUBLIC, UNKNOWN, digest, vectors_text
from .sweep import collisions
from ..syntax.verify_rtl import ROOT


class Coding(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((ROOT/HERE/"results.json").read_bytes())
        cls.cost = json.loads((ROOT/HERE/"cost.json").read_bytes())
        cls.rows = cls.report["cases"]

    def test_gray_and_counts(self):
        for w in range(1, 65):
            for pins, out in word(w).vectors:
                x = pins["data_in"]
                self.assertEqual(out["gray"], x ^ (x >> 1))
                y = out["binary"]
                self.assertEqual(y ^ (y >> 1), x)
                self.assertEqual(out["count"], x.bit_count())
                self.assertEqual(out["parity"], x.bit_count() % 2)
                self.assertEqual(out["leading"], w - x.bit_length())
                self.assertEqual(out["trailing"], (x & -x).bit_length() - 1 if x else w)
                self.assertEqual(out["multiple"], int(x.bit_count() > 1))
                self.assertEqual(out["position"], x.bit_length() - 1 if x.bit_count() == 1 else 0)
                self.assertEqual(out["valid"], int(x.bit_count() == 1))
                i = pins["index"]
                self.assertEqual(out["one_hot"], (1 << i) & ((1 << w)-1))
                self.assertEqual(out["in_range"], int(i < w))

    def test_sweep(self):
        for name, examples in (
            ("Word", (word(w) for w in range(1, 65))),
            ("Pairs", (collisions(w) for w in range(2, 65))),
            ("Select", (select(n, 3) for n in range(1, 17))),
            ("Wide", [select(16, 65, wide=True)]),
        ):
            log = sha256()
            total = 0
            for i, case in enumerate(examples, 1):
                log.update(vectors_text(case).encode())
                total += len(case.vectors)
                if name == "Pairs":
                    w = case.params["W"]
                    self.assertEqual(len({pins["data_in"] for pins, _ in case.vectors}), w*(w-1)//2)
                    self.assertTrue(all(y["multiple"] and not y["position"] and not y["valid"]
                                        for _, y in case.vectors))
                if case.name == "Select":
                    n, w = case.params["N"], case.params["W"]
                    for pins, y in case.vectors:
                        idx = pins["index"]
                        self.assertEqual(y["data_out"], (pins["words"] >> (idx*w)) % (1 << w))
                        self.assertEqual(y["valid"], int(idx < n))
            self.assertEqual(self.report["sweep"][name],
                             dict(sha256=log.hexdigest(), configurations=i, samples=total))
        self.assertEqual(self.report["sweep"]["Pairs"]["samples"], 43680)

    def test_sources_traces_and_faults(self):
        self.assertEqual(self.report["files"], inventory())
        self.assertEqual(len(self.rows), 24)
        for case, variant in plans():
            row = self.rows[f"{case.key}/{variant}"]
            self.assertEqual(row["vectors"], sha256(vectors_text(case).encode()).hexdigest())
            self.assertEqual(row["samples"], len(case.vectors))
            fault = variant == "fault"
            outcome = "detected" if fault else "passed"
            self.assertEqual(row["engines"]["interpreter"], outcome)
            self.assertEqual(row["engines"]["orc"], "E_TARGET" if case.key == "Select_N16_W65" else outcome)
            self.assertEqual(set(row["cost"]), set(FORMATS))
            self.assertEqual(row["unknown_before"], None if fault else UNKNOWN.get(case.key))
            self.assertEqual(row["first_difference"], list(FAULTS[case.key][-1]) if fault else None)
            if not fault:
                for cells in row["cost"].values():
                    self.assertEqual(cells["flops"], case.state_bits)
            if variant == "explicit":
                self.assertEqual(row["vectors"], self.rows[case.key+"/group"]["vectors"])

    def test_cost_in_isolation(self):
        self.assertEqual(self.cost["reference"], digest(ROOT/HERE/"ref/XOneHotEncode.xum"))
        self.assertEqual(self.cost["compiler"], self.report["tools"]["compiler"])
        self.assertEqual(self.cost["yosys"], self.report["tools"]["yosys"])
        records = self.cost["results"]
        self.assertEqual(len(records), 24)
        for key, row in records.items():
            if key.startswith("ref/"):
                trial = records[key[4:]]["costs"]["XOneHotEncode"]
                self.assertTrue(all(now < old for now, old in zip(trial, row["costs"]["XOneHotEncode"],
                                                                   strict=True)))
            else:
                case, fmt = key.split("/")
                self.assertEqual(row["source"], self.rows[case+"/group"]["outputs"][fmt])
                expected = (set(PUBLIC) - {"XMux"}) if case.startswith("Word") else {"XMux"}
                self.assertEqual(row["costs"].keys(), expected)

    def test_prior_exports_and_wide_hardware(self):
        old = json.loads((ROOT/HERE/"prior.json").read_bytes())
        self.assertEqual(old["tools"], self.report["tools"])
        for path, value in old["library"].items():
            current = self.report["files"][path]
            self.assertEqual(current != value, path.endswith("/XOneHotEncode.xum"))
        self.assertEqual(self.cost["reference"], old["library"]["stdlib/std/XOneHotEncode.xum"])
        for key, before in old["cases"].items():
            after = self.rows[key]
            if key.startswith("Word"):
                self.assertEqual(before["vectors"], after["vectors"])
                for fmt in FORMATS:
                    item = self.cost["results"][f"ref/{key.split('/')[0]}/{fmt}"]
                    self.assertEqual(before["outputs"][fmt], item["source"])
            else:
                self.assertEqual(before["samples"], 1056)
                self.assertEqual(before["vectors"], self.report["sweep"]["Wide"]["sha256"])
                for k in ("engines", "outputs", "cost"):
                    self.assertEqual(before[k], after[k])

    def test_rejection_boundaries(self):
        rules = dict(zero="E_PARAM", unbound="E_IMPORT", stale="E_STALE_MAP",
                     XCount8="E_VISIBILITY", XPad64="E_VISIBILITY")
        rules.update({key: "E_CONSTRAINT" for key in PUBLIC if key != "XBinaryToGray"})
        self.assertEqual(rules.keys(), self.report["refusals"].keys())
        for name, code in rules.items():
            self.assertIn(code+":", self.report["refusals"][name])
