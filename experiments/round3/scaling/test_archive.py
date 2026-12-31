"""Reconstruct the vectors with the standard library only, including expected failures."""
from hashlib import sha256
import json
import unittest

from . import HERE, ports
from .build import CURRENT, PUBLIC
from .execute import files_for
from .hardware import word
from .oracle import strip, logged, FAULTS, LOG_FAULTS


class Frozen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.results = json.loads((HERE / "results.json").read_text())
        cls.cases = cls.results["cases"]

    def test_inventory(self):
        self.assertEqual(self.results["mode"], "full")
        self.assertEqual(self.results["tools"]["current"], CURRENT)
        self.assertEqual(self.results["tools"]["public"], PUBLIC)
        self.assertEqual(json.loads((HERE / "first.json").read_text())["status"], 1)
        self.assertEqual(len(self.cases), 33)
        for name, trial in self.cases.items():
            log = trial["top"] == "ScaleLog"
            width = trial["width"]
            fault = name.split("-")[-1]
            fault = fault if fault in FAULTS or fault in LOG_FAULTS else None
            files = files_for(trial["style"], width, log, fault)
            # The archived netmap records original names as well as source bytes.
            self.assertEqual(trial["sources"], {k.removesuffix(".xum") + ".xdl": sha256(v.encode()).hexdigest()
                                                for k, v in files.items()})
            inputs = sha256()
            count = 0
            for row in (logged(False) if log else strip(width, False)):
                for clk in ((0, 1) if log else (None,)):
                    data = row["inputs"] | (dict(clk=clk) if log else {})
                    inputs.update((json.dumps(dict(inputs=data))+"\n").encode())
                count += 1
                if fault and count == (4 if log else FAULTS[fault][2][0]):
                    break
            self.assertEqual((trial["samples"], trial["inputs"]), (count, inputs.hexdigest()))
            self.assertEqual(set(trial["hardware"]), {"sv", "v", "rtlil", "gates"})
            if log:
                self.assertIn("E_TARGET", trial["checks"]["orc"])
                self.assertIsNone(trial["checks"]["ordinary"]["first"])
                if not fault:
                    self.assertIsNone(trial["checks"]["bits"]["first"])
            else:
                expected = list(FAULTS[fault][2]) if fault else None
                self.assertEqual(trial["checks"], dict(orc=expected, interpreter=expected))

    def test_faults(self):
        for prefix in ("", "typed-", "suffix-"):
            for name, (_, _, (n, key, want, got)) in FAULTS.items():
                width = ports(4, False).outputs[key]
                diff = [n, "after", key, word(want, width), word(got, width)]
                for m in self.cases[prefix+name]["hardware"].values():
                    self.assertEqual((m["raw_first"], m["mapped_first"]), (diff, diff))
            for name, (_, _, (want, got)) in LOG_FAULTS.items():
                case = self.cases[prefix+name]
                first = case["checks"]["bits"]["first"]
                self.assertEqual((first["event"], first["phase"], first["pin"]), (8, "after", "history"))
                self.assertEqual((word(first["expected"], 8), word(first["actual"], 8)), (want, got))
                for m in case["hardware"].values():
                    self.assertEqual(m["raw_first"], [4, "after", "history", want, got])
                    if name == "lost":
                        self.assertFalse(m["mapped_matches_prediction"])
                        self.assertEqual(m["mapped_first"], [2, "after", "history", "xxxxxxxx", "xxxx0xxx"])
                    else:
                        self.assertEqual(m["mapped_first"], m["raw_first"])

    def test_transfer(self):
        transfer = self.results["transfer"]
        self.assertEqual(transfer["ranges"]["tail"]["status"], "unknown")
        self.assertEqual(transfer["ranges"]["ring"]["status"], "intentional_wrap")
        self.assertEqual(transfer["diagnostics"]["stale"]["code"], "E_TYPE")
        self.assertEqual(transfer["ScaleLog"]["estimate"]["storage_bits"], 128)
        self.assertEqual(transfer["ScaleLog"]["dependency"]["direct"], ["ScaleLog.pipe"])
        for stem in ("w4", "w5", "log"):
            for label in ("trial", "typed", "suffix"):
                self.assertEqual(self.cases[label+"-"+stem]["hardware"], self.cases["current-"+stem]["hardware"])

    def test_pairs(self):
        cost = json.loads((HERE / "cost.json").read_text())
        case = self.cases["current-log"]
        self.assertEqual((cost["compiler"], cost["inputs"]),
                         (self.results["tools"]["compilers"]["current"], case["inputs"]))
        self.assertEqual(len(cost["reporting"]["samples_ns"]), 101)
        self.assertEqual(len(cost["samples"]), 101)
        for n, r in enumerate(cost["samples"]):
            self.assertEqual(r["first"], "bits" if n % 2 else "plain")
            for k in ("plain", "bits"):
                self.assertEqual(r[k]["cli_ns"] + r[k]["check_ns"], r[k]["checked_ns"])
