"""Compare all mapped endpoint pairs against EventMeter equations and physical faults."""

from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import tomllib
import unittest

from extensions.ihp.sg13g2.engine.dual import intent, inventory
from extensions.ihp.sg13g2.engine.timing.mapping import script
from extensions.ihp.sg13g2.engine.timing.sg13g2 import LIBRARIES, LIBRARY_PREFIX, TYPICAL


PROJECT = Path(__file__).resolve().parents[2] / "examples/stage61"
XUMI = Path(os.getenv("XUMI_COMPILER", "target/release/xumi")).resolve()
LIBERTY = os.getenv("XUMI_LIBERTY")


def oracle(reset):
    """Counter bit i depends on the increment control and bits 0 through i."""
    for req, ack, seen, control, ready, state, out, clear in (
            ("req", "ack", "confirmed", "offer", "ready", "accepted", "sent", "tx_rst"),
            ("ack", "req", "arrived", "take", "pending", "delivered", "received", "rx_rst")):
        local, other = f"link.{req}[0]", f"link.{ack}[0]"
        final, first = f"link.{seen}[0]", "link.xumi$"+seen+"$meta[0]"
        yield local, ready
        yield final, ready
        yield other, first
        yield first, final
        if reset:
            yield clear, first
            yield clear, final
        terms = [control, local, final]
        if reset:
            terms.append(clear)
        for signal in terms:
            yield signal, local
        for i in range(3):
            bit = f"{state}[{i}]"
            terms.append(bit)
            for signal in terms:
                yield signal, bit
            yield bit, f"{out}[{i}]"


def mapped(work, polarity):
    work.mkdir()
    spec = tomllib.loads((PROJECT / "related.toml").read_text())
    for file in ("EventMeter.xum", "Toggle.xum"):
        text = (PROJECT / file).read_text()
        if polarity == "low":
            text = text.replace("reset sync high(", "reset sync low(")
        if polarity is None:
            for name in ("tx_rst", "rx_rst"):
                text = (text.replace(f", in {name}: reset", "").replace(f", {name} = {name}", "")
                        .replace(f"reset sync high({name})", "reset none"))
            text = text.replace(" = 0\n", "\n")
            spec.pop("resets", None)
        (work / file).write_text(text)
    cmd = [XUMI, "EventMeter.xum", "--lib", "Toggle.xum", "--timing", PROJECT / "budgets.xumt"]
    for fmt in ("ir", "netmap", "rtlil"):
        subprocess.run([*cmd, "--emit", fmt, "-o", "design." + fmt], cwd=work, check=True)
    lib = (Path(LIBERTY) / (LIBRARY_PREFIX + TYPICAL + ".lib")).read_bytes()
    if sha256(lib).hexdigest() != LIBRARIES[TYPICAL]:
        raise ValueError("unexpected SG13G2 model")
    (work / "map.lib").write_bytes(lib)
    (work / "map.ys").write_text(script("EventMeter"))
    subprocess.run(["yosys", "-q", "-s", "map.ys"], cwd=work, check=True)
    module = json.loads((work / "cells.json").read_bytes())["modules"]["EventMeter"]
    meta = json.loads((work / "design.netmap").read_bytes())
    graph = json.loads((work / "design.ir").read_bytes())
    return module, meta, graph, *intent.resolve(meta, graph, spec)


@unittest.skipUnless(LIBERTY and XUMI.is_file() and shutil.which("yosys"),
                     "requires Xumi, Yosys and the pinned typical SG13G2 model")
class PhysicalInventory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with TemporaryDirectory() as base:
            cls.cases = {kind: mapped(Path(base) / str(kind), kind) for kind in ("high", "low", None)}

    def test_complete_launch_and_capture_cones(self):
        for kind, case in self.cases.items():
            with self.subTest(reset=kind):
                args = deepcopy(case)
                report = inventory.inspect(*args)
                expected = list(oracle(kind is not None))
                self.assertEqual(len(expected), 50 if kind is None else 62)
                # Resolve cell identities independently from Q wiring, without using aliases.
                module = args[0]
                physical = {}
                for name, row in module["netnames"].items():
                    if name in ("accepted", "delivered") or name.startswith("link."):
                        for i, bit in enumerate(row["bits"]):
                            physical[bit] = f"{name}[{i}]"
                cells = {cell: physical[row["connections"]["Q"][0]]
                         for cell, row in module["cells"].items() if row["type"] == "sg13g2_dfrbpq_1"}
                self.assertEqual(len(cells), 12)
                for cell, label in cells.items():
                    self.assertEqual(report["aliases"][cell][0]["signal"], "EventMeter." + label)
                    tx = label.startswith(("accepted", "link.req", "link.confirmed", "link.xumi$confirmed"))
                    self.assertEqual(report["registers"][cell], "tx_clk" if tx else "rx_clk")
                self.assertCountEqual(expected, [(cells[a[:-2]] if a.endswith("/Q") else a,
                                                  cells[b[:-2]] if b.endswith("/D") else b)
                                                 for a, b in report["pairs"]])

    def test_corrupt_netlist_cannot_authorize_exceptions(self):
        original = self.cases["high"]
        launched = inventory.inspect(*deepcopy(original))
        regs = {v[0]["signal"].removeprefix("EventMeter."): key for key, v in launched["aliases"].items()}
        for fault, code in (("clock", "E_CLOCK"), ("reset_pin", "E_PIN"), ("wrong_reset", "E_CHAIN"),
                            ("swapped_operands", "E_CHAIN"), ("new_cdc", "E_CROSSING"),
                            ("missing_stage_mark", "E_MARKER"), ("extra_meta_sink", "E_CHAIN"),
                            ("latch", "E_MODEL"), ("no_clear_path", "E_RESET"),
                            ("lost_alias", "E_STATE"), ("shorted_q", "E_PIN")):
            with self.subTest(fault=fault), self.assertRaisesRegex(ValueError, code):
                args = deepcopy(original)
                module = args[0]
                cells, ports, nets = module["cells"], module["ports"], module["netnames"]
                count = cells[regs["accepted[1]"]]
                pins = count["connections"]
                first = cells[regs["link.xumi$arrived$meta[0]"]]["connections"]
                clear, = (c["connections"] for c in cells.values() if c["type"] == "sg13g2_nor2b_1"
                          and c["connections"]["Y"] == first["D"])
                if fault == "clock":
                    pins["CLK"] = ports["rx_clk"]["bits"]
                elif fault == "reset_pin":
                    pins["RESET_B"] = ports["tx_rst"]["bits"]
                elif fault == "wrong_reset":
                    clear["A"] = ports["tx_rst"]["bits"]
                elif fault == "swapped_operands":
                    clear["A"], clear["B_N"] = clear["B_N"], clear["A"]
                elif fault == "new_cdc":
                    pins["D"] = ports["received"]["bits"][:1]
                elif fault == "missing_stage_mark":
                    del nets["link.xumi$arrived$meta"]["attributes"]["ASYNC_REG"]
                elif fault == "extra_meta_sink":
                    ports["received"]["bits"][0] = first["Q"][0]
                elif fault == "latch":
                    count["type"] = "sg13g2_dlhq_1"
                elif fault == "no_clear_path":
                    pins["D"] = pins["Q"]
                elif fault == "lost_alias":
                    del nets["accepted"]
                elif fault == "shorted_q":
                    pins["Q"] = first["Q"]
                inventory.inspect(*args)
