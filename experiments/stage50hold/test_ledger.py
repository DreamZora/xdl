"""Offline verification of the disclosed oracle, source edits and replay coverage."""

from hashlib import sha256
import json
import unittest

from ..stage6a.oracle import vectors_text
from ..stage8a.tracking import FORMATS
from . import HERE, MODES, SEAL, case, inject, sealed
from .oracle import WIDTHS, FAULTS, rows


class Ledger(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.first = json.loads((HERE / "first.json").read_bytes())
        cls.report = json.loads((HERE / "results.json").read_bytes())

    def test_sealed(self):
        sealed()
        self.assertEqual(self.first["seal"], SEAL)
        self.assertEqual(self.report["seal"], SEAL)
        self.assertEqual(set(self.first["builds"]), {"interpreter", "orc"})
        self.assertEqual(self.report["builds"], self.first["builds"])

    def test_legacy_outputs(self):
        legacy = json.loads((HERE / "legacy.json").read_bytes())
        self.assertEqual(set(legacy["cases"]), {case(*w).key for w in WIDTHS})
        for key, data in legacy["cases"].items():
            clean = self.report["cases"][key + "/ordinary/clean"]
            self.assertEqual(data["files"], clean["files"])
            self.assertEqual(data["outputs"], {t: clean["outputs"][t]["sha256"] for t in FORMATS})
            self.assertEqual(data["netmap"], clean["netmap"])
            self.assertEqual(data["interpreter"], clean["engines"]["interpreter"])
            for name in ("umul", "smul"):
                self.assertIn(f"E_CALL: unknown function or wrong arity: {name}/2", data["rejected"][name])

    def test_edits(self):
        data = json.loads((HERE / "time.json").read_bytes())
        self.assertEqual(data["compiler"], self.first["builds"]["interpreter"])
        self.assertEqual(data["key"], case(*WIDTHS[-1]).key)
        self.assertEqual(len(data["measurements"]), 101)
        for k in MODES:
            self.assertEqual(data["sources"][k], self.first["cases"][data["key"]+f"/{k}/clean"]["files"])
        self.assertEqual(data["sources"]["ordinary"], data["sources"]["repeat"])
        for names, trial in data["measurements"]:
            self.assertEqual(sorted(names), ["native", "ordinary", "repeat"])
            self.assertEqual(len(trial), 3)
            for error, one, end in trial:
                self.assertTrue(error > 0 and 0 < one < end)

    def test_credit_and_events(self):
        total = [0]*7
        for a, b in WIDTHS:
            w = a + b
            modulus = 2**(w+1)
            seq = list(rows(a, b))
            settle = wraps = accepted = stalls = paid = dropped = both = 0
            covered = set()
            for i, event in enumerate(seq):
                x, p, q = event["inputs"], event["before"], event["expect"]
                if i:
                    prev = seq[i-1]
                    for k in set(p)-{"available"}:
                        self.assertEqual(prev["expect"][k], p[k])
                    old = prev["inputs"]
                    if old["offer"] and not prev["before"]["available"] and not (old["rst"] or old["cancel"]):
                        for k in ("count", "rate", "diff", "pnl", "receipt", "offer"):
                            self.assertEqual(x[k], old[k])
                clear = x["rst"] or x["cancel"]
                if clear and p["present"]:
                    dropped += 1
                if x["rst"]:
                    settle = 0
                if not clear and p["present"] and x["take"]:
                    change = p["adjust"] - (2**w if p["adjust"] >= 2**(w-1) else 0)
                    amount = settle + p["gross"] + change
                    wraps += int(amount < 0 or amount >= modulus)
                    settle = amount % modulus
                    paid += 1
                self.assertEqual(q["balance"], settle)
                if not clear and p["available"] and x["offer"]:
                    accepted += 1
                    both += p["present"]
                    self.assertEqual(q["tag"], x["receipt"])
                    self.assertEqual(q["present"], 1)
                    self.assertEqual(q["gross"], x["count"]*x["rate"])
                    # Compute by subtracting the two high-bit corrections in the unsigned ring.
                    corrected = x["diff"]*x["pnl"] - (x["diff"] >> (a-1))*(x["pnl"] << a)
                    corrected -= (x["pnl"] >> (b-1))*(x["diff"] << b)
                    self.assertEqual(q["adjust"], corrected % 2**w)
                    if (x["count"], x["rate"]) == (x["diff"], x["pnl"]):
                        covered.add((x["count"], x["rate"]))
                if not p["available"] and not clear:
                    stalls += 1
                    self.assertEqual(p, q)
            if w <= 12:
                self.assertEqual(len(covered), 2**w)
            self.assertEqual(accepted, paid+dropped)
            stats = [len(seq), accepted, paid, both, dropped, stalls, wraps]
            self.assertTrue(all(stats))
            total = [u+v for u, v in zip(total, stats)]
        self.assertEqual(total, [5635, 4936, 4835, 4771, 101, 477, 567])

    def test_product_cells_and_state(self):
        for a, b in WIDTHS:
            design = case(a, b)
            for mode in MODES:
                result = self.report["cases"][f"{design.key}/{mode}/clean"]
                self.assertEqual((result["instances"], result["definitions"]),
                                 (0, 1) if mode == "native" else (33, 7))
                for target, record in result["outputs"].items():
                    bits = design.state_bits
                    if a == 1 and (target != "gates" or mode == "native"):
                        bits -= 1
                    self.assertEqual(record["flops"], bits)
                    products = []
                    if mode == "native" and target != "gates":
                        widths = [a, b] if target == "rtlil" else [a+b]*2
                        products = [widths + [a+b, sign, sign] for sign in (0, 1)]
                    self.assertEqual(record["products"], products)
        result = self.report["cases"]["Ledger_A13_B9/native/clean"]["outputs"]
        self.assertEqual([(result[f]["combinational"], result[f]["depth"]) for f in FORMATS],
                         [(1743, 29), (1743, 29), (1743, 29), (1053, 57)])

    def test_configuration_and_failures(self):
        cases = self.report["cases"]
        self.assertEqual(len(cases), len(MODES)*len(WIDTHS)*(1+len(FAULTS)))
        self.assertEqual(len(self.first["cases"]), len(MODES)*len(WIDTHS))
        for widths in WIDTHS:
            design = case(*widths)
            vector_hash = sha256(vectors_text(design).encode()).hexdigest()
            for mode in MODES:
                for name in [None, *FAULTS]:
                    key = f"{design.key}/{mode}/{name or 'clean'}"
                    result = cases[key]
                    text, fault = inject(design, mode, name)
                    self.assertEqual(result["files"]["Ledger.xdl"], sha256(text.encode()).hexdigest())
                    self.assertEqual(result["vectors"], vector_hash)
                    self.assertEqual(result["samples"], len(design.vectors))
                    self.assertEqual(result["fault"], list(fault) if fault else None)
                    self.assertEqual(set(result["engines"]), {"interpreter", "orc"})
                    for engine, run in result["engines"].items():
                        self.assertEqual(run["code"], int(fault is not None))
                        self.assertEqual(run["argv"][-3], engine)
                        if fault:
                            self.assertIn(f"E_MISMATCH: sample {fault[0]} phase=after signal={fault[2]} "
                                          f"expected={fault[3]} actual={fault[4]}", run["error"])
                        else:
                            self.assertEqual(run["error"], "")
                    self.assertEqual(set(result["outputs"]), set(FORMATS))
                    for hw in result["outputs"].values():
                        self.assertEqual(hw["raw_state"], design.state_bits)
                    if not name:
                        first = self.first["cases"][key]
                        self.assertEqual(first, {k: result[k] for k in first})
                        self.assertEqual(result["instances"] == 0, mode == "native")


if __name__ == "__main__":
    unittest.main()
