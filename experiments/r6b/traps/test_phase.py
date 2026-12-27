"""Guard the pin attribution independently of Yosys's net and cell numbering."""
import json
import unittest

from .phase import HERE, pins


class Attribution(unittest.TestCase):
    def test_reject_missing_and_shared_q(self):
        module = dict(cells={"ff": dict(type="$dff", connections=dict(Q=[1, 2]))},
                      netnames={"a": dict(bits=[1]), "b": dict(bits=[2]), "alias": dict(bits=[1])})
        q, labels, missing = pins(module, dict(a=1, b=1))
        self.assertEqual(set(q), {1, 2})
        self.assertEqual(labels, {1: "a[0]", 2: "b[0]"})
        self.assertFalse(missing)
        with self.assertRaisesRegex(ValueError, "unattributed"):
            pins(module, dict(a=1))
        with self.assertRaisesRegex(ValueError, "unique Q"):
            pins(module, dict(a=1, alias=1, b=1))

    def test_fsm_control(self):
        report = json.loads((HERE/"phase.json").read_text())
        baseline = json.loads((HERE/"results.json").read_text())
        self.assertEqual(report["vectors_sha256"], baseline["vectors_sha256"])
        for fmt in ("v", "sv", "rtlil", "gates"):
            old = baseline["hardware"][fmt]
            self.assertEqual(report[fmt]["sha256"], old["sha256"])
            self.assertEqual(report[fmt]["original"]["flops"], old["flops"])
            variants = ["original", "control"]
            if fmt in ("rtlil", "gates"):
                variants.append("unmap_reset")
            for key in variants:
                item = report[fmt][key]
                onehot = (fmt in ("v", "sv") and key == "original"
                          or fmt == "rtlil" and key == "unmap_reset")
                self.assertEqual(item["other_sha256"], report["v"]["original"]["other_sha256"])
                self.assertEqual(item["other_bits"], 1319)
                self.assertEqual(item["phase_bits"], 7 if onehot else 3)
                self.assertEqual(item["onehot"], onehot)
                self.assertEqual(item["flops"], 1319 + item["phase_bits"])
                self.assertEqual(len(item["recode"]), 7 if onehot else 0)
                self.assertEqual(item["omitted"], {
                    "csr.epc": [0, 1], "csr.vector": [0, 1],
                    "csr.enables": [i for i in range(32) if i not in (3, 7, 11)],
                    "pending_cause": list(range(4, 32)),
                })
                if onehot:
                    self.assertEqual([item["recode"][f"{i:03b}"][::-1].index("1") for i in range(7)],
                                     [0, 4, 2, 6, 1, 5, 3])
