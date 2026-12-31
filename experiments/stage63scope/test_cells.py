"""Inspect generic flip-flops independently of the IR consumer counts."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from .cases import Reset, projects, rejected


def lower(work, command):
    subprocess.run([*command, "--emit", "v", "-o", "design.v"], cwd=work, check=True, timeout=10)
    script = ("read_verilog design.v; hierarchy -auto-top; proc; flatten; "
              "opt_dff; opt_clean; write_json cells.json")
    subprocess.run(["yosys", "-Qqp", script], cwd=work, check=True, timeout=30)
    module, = json.loads((work / "cells.json").read_bytes())["modules"].values()
    return module


@unittest.skipUnless(shutil.which("yosys"), "needs Yosys 0.52")
class Cells(unittest.TestCase):
    def test_register_controls(self):
        for name, case in projects():
            with self.subTest(name=name), TemporaryDirectory() as tmp:
                work = Path(tmp)
                cmd = case.command(work)
                if name == "both":
                    self.assertIn("dual-edge", rejected(work, [*cmd, "--emit", "v"], "E_TARGET"))
                    continue
                module = lower(work, cmd)
                domains = case.domains.copy()
                if name == "data":
                    # A conditional data assignment can yield the same cell as Short.
                    domains = {"io": Reset("rst", "clk", {"held": 1})}
                if name == "ram":
                    domains = {"default": Reset("rst", "clk", {"result": 8})}
                    self.check_write_enable(module)
                self.check_flops(module, domains)

    def check_flops(self, module, domains):
        bits = {key: net["bits"] for key, net in module["netnames"].items()}
        cells = [c for c in module["cells"].values() if "dff" in c["type"]]
        by_q = {tuple(c["connections"]["Q"]): c for c in cells}
        self.assertEqual(len(cells), len(by_q))

        def check_one(name, width, owner, mode, reset, high, value):
            pin = "SRST" if mode == "sync" else "ARST"
            self.assertEqual(len(bits[name]), width)
            cell = by_q.pop(tuple(bits[name]))
            self.assertIn(cell["type"], ("$sdff", "$sdffe") if mode == "sync" else ("$adff",))
            wires, params = cell["connections"], cell["parameters"]
            self.assertEqual(wires["CLK"], bits[owner.clock])
            self.assertEqual(int(params["CLK_POLARITY"], 2), owner.edge == "rising")
            self.assertEqual(wires[pin], reset)
            self.assertEqual(int(params[pin+"_POLARITY"], 2), high)
            self.assertEqual(int(params[pin+"_VALUE"], 2), value)
            return wires

        for domain, owner in domains.items():
            reset, high = bits[owner.pin], owner.high
            if owner.mode == "async_sync":
                chain = check_one(f"xumi${domain}$release", 2, owner, "async", reset, high, 3)
                self.assertEqual(chain["D"], ["0", chain["Q"][0]])
                reset, high = [chain["Q"][1]], True
            for name, width in owner.registers.items():
                check_one(name, width, owner, owner.mode, reset, high, 0)
        self.assertFalse(by_q, "unclaimed register")

    def check_write_enable(self, module):
        # Raw proc emits one word-wide write per mask bit. Each EN selector
        # must include the independent condition !rst & we & (waddr < 5).
        bits = {k: v["bits"] for k, v in module["ports"].items()}
        cells = list(module["cells"].values())
        drivers = {tuple(c["connections"]["Y"]): c for c in cells if "Y" in c["connections"]}

        def inputs(out, kind):
            cell = drivers[tuple(out)]
            self.assertEqual(cell["type"], kind)
            return cell["connections"]

        masks = []
        for cell in cells:
            if cell["type"] != "$memwr_v2":
                continue
            wires = cell["connections"]
            self.assertEqual(wires["CLK"], bits["clk"])
            self.assertEqual(int(cell["parameters"]["CLK_POLARITY"], 2), 1)
            mux = inputs(wires["EN"], "$mux")
            self.assertEqual(mux["A"], ["0"] * 8)
            i = mux["B"].index("1")
            self.assertEqual(mux["B"], ["0"] * i + ["1"] + ["0"] * (7 - i))
            masks.append(i)
            lane = inputs(mux["S"], "$logic_and")
            self.assertEqual(lane["B"], [bits["mask"][i]])
            valid = inputs(lane["A"], "$logic_and")
            addr = inputs(valid["B"], "$lt")
            self.assertEqual((addr["A"], addr["B"]), (bits["waddr"], ["1", "0", "1"]))
            allow = inputs(valid["A"], "$logic_and")
            self.assertEqual(allow["B"], bits["we"])
            self.assertEqual(inputs(allow["A"], "$logic_not")["A"], bits["rst"])
        self.assertCountEqual(masks, range(8))
