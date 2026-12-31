"""Check the proof inputs and witnesses without Yosys. Real proofs require the replay files."""
from copy import deepcopy
from hashlib import sha256
from itertools import product
import unittest

from xumi_tools.project import digest
from ..stage30c.measure import load
from ..stage40b import HERE as OLD
from . import FAULTS, FORMATS, HERE, check_wiring, script, witness_cases


class QueueStep(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = load(HERE/"proofs.json")
        cls.hardware = load(HERE/"hardware.json")

    def test_every_netlist_and_script(self):
        self.assertEqual(self.archive["checker"], digest(HERE/"step.v"))
        self.assertEqual(self.archive["yosys"], self.hardware["tools"]["yosys"])
        self.assertEqual(self.archive["prior"], digest(OLD/"proofs.json"))
        self.assertEqual(len(self.archive["cases"]), 4)
        for lag, fmt in product((2, 3), FORMATS):
            cases = self.archive["cases"][f"{lag}-{fmt}"]
            source = self.hardware["cases"][f"{lag}-normal"]["hardware"][fmt]["source"]
            self.assertEqual(cases["normal"]["netlist"], source)
            self.assertEqual(cases["normal"]["proved"], 4)
            self.assertEqual(cases["normal"]["witnessed"], 18)
            self.assertEqual(len({case["netlist"] for case in cases.values()}), 3)
            for fault in (None, *FAULTS):
                text = script(fmt, lag, fault)
                self.assertEqual(cases[fault or "normal"]["script"], sha256(text.encode()).hexdigest())
                if fault:
                    self.assertIn("-falsify", text)
                else:
                    self.assertEqual(text.count("-prove ok 1"), 4)
                    self.assertEqual(text.count("-set-at 1 legal 1 -prove-skip 1"), 1)
                    self.assertEqual(text.count("sat -seq 1 "), 18)

    def test_occupancy_and_handshake_witnesses(self):
        witnesses = list(witness_cases())
        self.assertEqual(witnesses, self.archive["witnesses"])
        combinations = {(q, r, y) for q, r, y in product(range(5), range(2), range(2)) if q+r <= 4}
        self.assertEqual({(w["queued"], w["returned"], w["ready_out"]) for w in witnesses},
                         combinations)
        for row in witnesses:
            count = row["queued"] + row["returned"]
            self.assertEqual(row["occupied"], count)
            self.assertEqual(row["take"], int(count > 0 and row["ready_out"]))
            self.assertEqual(row["enter"], int(count < 4 or row["take"]))

    def test_payload_mistake_preserves_length(self):
        for cases in self.archive["cases"].values():
            self.assertEqual(cases["prefix"]["counterexample"], {"queued": 1, "active": 0})
            example = cases["payload"]["counterexample"]
            self.assertEqual(example["next_q2"], example["q1"])
            self.assertNotEqual(example["next_q2"], example["q3"])
            self.assertTrue(all(0 <= value < (1 << 83) for value in example.values()))

    def test_reject_wrong_return_bus_before_abstraction(self):
        signals = dict(clk=[1], req=list(range(2, 67)), valid=[67], multiple=[68],
                       selected=list(range(69, 134)))
        directions = {k: "input" if k in ("clk", "req") else "output" for k in signals}
        netnames = {(k if directions[k] == "input" else "core$"+k): {"bits": bits}
                    for k, bits in signals.items()}
        core = dict(type="Probe$W$65", port_directions=directions, connections=deepcopy(signals))
        top = dict(cells={"core": core}, netnames=netnames, ports=netnames)
        modules = {"Probe$W$65": {}, "Dispatch": top}
        check_wiring(modules)
        core["connections"]["selected"].reverse()
        with self.assertRaisesRegex(ValueError, "unexpected binding"):
            check_wiring(modules)
        core["connections"]["selected"].reverse()
        core["connections"]["valid"] = [68]
        netnames["core$valid"]["bits"] = [68]
        with self.assertRaisesRegex(ValueError, "aliased"):
            check_wiring(modules)
