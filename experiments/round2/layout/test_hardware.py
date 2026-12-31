import json
from pathlib import Path
import unittest

from . import ROOT, scratch, tile, window
from .hardware import check_gates, check_ports


class PhysicalPorts(unittest.TestCase):
    def test_missing_or_additional_port(self):
        memory = dict(width=1, depth=2, address_width=1)
        params = dict(MEMID="bank", SIZE="10", WIDTH="1", OFFSET="0",
                      RD_PORTS="1", WR_PORTS="1", RD_CLK_ENABLE="0",
                      WR_CLK_ENABLE="1", WR_CLK_POLARITY="1", INIT="xx")
        pins = dict(RD_ADDR=[3], RD_EN=["1"], RD_DATA=[4],
                    WR_ADDR=[3], WR_CLK=[2], WR_EN=[5], WR_DATA=[6])
        cell = dict(type="$mem_v2", parameters=params, connections=pins)
        module = dict(cells=dict(data=cell), ports=dict(clk=dict(bits=[2])))
        check_ports(module, dict(bank=memory), None)
        for port in ("RD_PORTS", "WR_PORTS"):
            for value in ("0", "10"):
                params[port] = value
                with self.assertRaisesRegex(ValueError, "expected 1R1W"):
                    check_ports(module, dict(bank=memory), None)
            params[port] = "1"
        module["cells"]["copy"] = cell
        with self.assertRaisesRegex(ValueError, "duplicate or unexpected storage bank"):
            check_ports(module, dict(bank=memory), None)

    def test_shared_data_flop(self):
        memories = {key: dict(width=1, depth=1) for key in ("a", "b")}
        module = dict(ports=dict(clk=dict(bits=[2])), cells={}, netnames={})
        for name, bit in zip(memories, [3, 4]):
            module["cells"][name] = dict(type="$_DFFE_PP_", connections=dict(C=[2], Q=[bit]))
            module["netnames"]["xumi$" + name + "$0"] = dict(attributes={}, bits=[bit])
        check_gates(module, memories, None)
        module["netnames"]["xumi$b$0"]["bits"] = [3]
        with self.assertRaisesRegex(ValueError, r"b\[0\]: aliased state"):
            check_gates(module, memories, None)

    def test_archive(self):
        report = json.loads(Path(__file__).with_name("results.json").read_bytes())
        self.assertFalse(report["quick"])
        for factory, bits, samples in ((tile, 512, 6770), (window, 144, 778), (scratch, 8192, 102)):
            p = factory()
            result = report["designs"][p.path.stem]
            self.assertEqual(result["origins"], p.origins)
            self.assertEqual(result["banks"], p.banks)
            self.assertEqual(result["frozen_sha256"], p.digest)
            self.assertEqual(result["expanded_sha256"], p.digest)
            self.assertEqual(result["memory_bits"], bits)
            self.assertEqual(result["interpreter_samples"], samples)
            self.assertEqual(result["generated_lines"], len(p.lines))
            self.assertEqual(result["generated_bytes"], sum(map(len, p.lines.values())))
            self.assertEqual(result["original_bytes"], len(p.expand()))
            archive = json.loads((ROOT / result["archive"]).read_bytes())
            if factory is scratch:
                old = archive["endpoints"]["ScratchRam"]["targets"]
                self.assertEqual({t: r["sha256"] for t, r in result["targets"].items()}, old)
            else:
                old = archive["hardware"] if factory is tile else archive["designs"]["7x9x8"]["hardware"]
                self.assertEqual(result["targets"], {
                    t: dict(sha256=r["sha256"], mapped=r["mapped"]) for t, r in old.items()})
