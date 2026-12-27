"""Verify the archived scope and reconstruct every monitored pin from the stimulus."""
from hashlib import sha256
import json
from unittest import TestCase

from ..stage37 import MODELS
from ..stage39b.shared import transactions, word
from . import ARCHIVE, CASES, HERE
from .boundary import MASKS, targeted, verify
from .layout import location


def reference(depth):
    lines = []
    for i, (_, sample) in enumerate(transactions(depth), 1):
        mask = sample["mask"] if not sample["rst"] and sample["we"] else 0
        lines.append(f"W {i} {mask:04x} {sample['wdata']:04x} {sample['waddr']:03x} {sample['raddr']:03x}")
    for mask in MASKS:
        value = 0x1231 & mask
        # Derive each bit from the selected lanes of its own four-bit group.
        bits = []
        for bit in reversed(range(16)):
            adjacent = mask >> (4*(bit//4)) & 15
            bits.append("x" if adjacent and not mask & 1 << bit else str(value >> bit & 1))
        unknown = "".join(bits)
        opposite = int(unknown.replace("x", "1"), 2)
        data = f"{value:04x} {opposite:04x}"
        lines.append(f"M {mask:04x} {mask:04x} {data} {value:04x} {value:04x} "
                     f"{opposite:04x} {unknown} {opposite:04x} {opposite:04x}")
    lines.extend(f"R {i} {1<<i:04x}" for i in range(16))
    return "\n".join(lines)+"\n"


class Results(TestCase):
    @classmethod
    def setUpClass(cls):
        data = json.loads((HERE/"results.json").read_bytes())
        cls.tools = data["tools"]
        cls.rows = data["cases"]

    def test_exact_inputs_and_distinct_alternatives(self):
        self.assertEqual([(r["depth"], r["variant"]) for r in self.rows], sorted(CASES))
        self.assertEqual(len(self.rows), 6)
        self.assertEqual(len({r["netlist"] for r in self.rows}), 6)
        self.assertEqual(sum(r["bits"] for r in self.rows), 36864)
        for key, value in ARCHIVE["tools"].items():
            if key != "compilers":
                self.assertEqual(self.tools[key], value)
        for r in self.rows:
            case = CASES[r["depth"], r["variant"]]
            self.assertEqual(r["source"], case["output_sha256"])
            self.assertEqual(r["fallback"], case["distributed"]["trace"])
            self.assertEqual(r["layout"], {f"cells.0.{i}": list(range(4*i, 4*i+4)) for i in range(4)})
            self.assertEqual(r["bits"], 16*r["depth"])

    def test_blackbox_is_never_a_functional_pass(self):
        for version, filename in [("v0.52", "techlibs/ecp5/cells_sim.v"),
                                  ("v0.72", "techlibs/lattice/cells_sim_ecp5.v")]:
            self.assertEqual(self.tools["libraries"][version], MODELS[version]["sha256"][filename])
        for r in self.rows:
            self.assertEqual(r["models"]["v0.52"], r["models"]["v0.72"])
            model = r["models"]["v0.52"]
            self.assertEqual(model["status"], "not_verified")
            self.assertEqual((model["native"], model["distributed"]), ("blackbox", "no_blackbox"))
            separate_hold = r["variant"] == "forward_il"
            first = 2 if separate_hold else 1
            self.assertEqual(model["first"], f"{first} S xxxxxxxxxxxxxxxx 0000000000000000")
            self.assertEqual(model["expected"], word(0) if separate_hold else 0)

    def test_monitor_and_faults(self):
        for r in self.rows:
            depth, variant = r["depth"], r["variant"]
            data = reference(depth)
            expected = verify(data, depth, variant)
            held = "clocked_while_held" if variant == "forward_il" else "gated"
            self.assertEqual(expected["overlaps"], {"enabled": depth, held: depth*7//8})
            self.assertEqual((expected["masks"], expected["exposed"]), (24, 18))
            self.assertEqual(location(173, 3), ("INITVAL_15", 229))
            expected["bad_init"] = "cells.0.2 INITVAL_15[229] row 173 data bit 11"
            expected["bad_enable"] = (f"expected W {depth+8} aaaa 0737 001 001, "
                                      f"observed W {depth+8} aaa9 0737 001 001")
            expected["trace"] = sha256(data.encode()).hexdigest()
            self.assertEqual(r["boundary"], expected)

    def test_no_missing_or_replaced_observations(self):
        data = reference(256)
        for changed in (data.split("\n", 1)[1], data+"extra\n",
                        data.replace("000000000000xxx1", "0000000000000001"),
                        data.replace("R 14 4000", "R 14 8000"),
                        data.replace("W 264 aaaa", "W 264 aaa9")):
            with self.assertRaises(ValueError):
                verify(changed, 256, "manual_sv")

    def test_distributed_target_has_no_injected_outputs(self):
        inputs, outputs = targeted()
        self.assertEqual(len(inputs.splitlines()), 73)
        self.assertEqual(outputs.splitlines()[-1], "END 73")
        self.assertNotIn("x", outputs)
        for r in self.rows:
            self.assertEqual(r["distributed_extra"],
                             dict(cycles=73, observations=145, inputs=sha256(inputs.encode()).hexdigest(),
                                  output=sha256(outputs.encode()).hexdigest()))
