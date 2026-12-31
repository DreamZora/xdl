"""Adversarial fixtures for the observed queue and replay adapter."""
from copy import deepcopy
import unittest

from ...stage8b.system_hw.bench import compare
from . import vectors
from .structure import GRAPH, banks, connections, gate_banks, slots


def ram_queue():
    params = dict(SIZE="10", WIDTH="100000", ABITS="1", OFFSET="0", WR_CLK_ENABLE="1",
                  WR_CLK_POLARITY="1", RD_PORTS="1", WR_PORTS="1", RD_CLK_ENABLE="0",
                  INIT="x"*64)
    pins = dict(WR_CLK=[2], RD_EN=["1"], RD_ADDR=[3], WR_ADDR=[4],
                WR_DATA=[5]*32, WR_EN=[6]*32, RD_DATA=list(range(7, 39)))
    cells = {f"ram{i}": dict(type="$mem_v2", parameters=dict(params, MEMID=f"\\ram{i}"),
                            connections=deepcopy(pins)) for i in range(8)}
    return dict(ports=dict(clk=dict(bits=[2])), cells=cells)


def gate_queue():
    cells = {f"c{i}": dict(type="$_DFFE_PP_", connections=dict(C=[2], Q=[i])) for i in range(3, 515)}
    words = {}
    for i in range(16):
        first = 3 + 32*i
        words[f"xumi$ram{i//2}${i%2}"] = dict(attributes={}, bits=list(range(first, first+32)))
    return dict(ports=dict(clk=dict(bits=[2])), cells=cells, netnames=words)


class Hardware(unittest.TestCase):
    def test_word_banks(self):
        self.assertEqual(banks(ram_queue()), [f"ram{i}" for i in range(8)])
        for param, value in [("INIT", "0"*64), ("RD_CLK_ENABLE", "1"), ("WR_PORTS", "10"),
                             ("ABITS", "10"), ("MEMID", "\\ram2")]:
            module = ram_queue()
            module["cells"]["ram0"]["parameters"][param] = value
            with self.subTest(param=param), self.assertRaises(ValueError):
                banks(module)
        module = ram_queue()
        module["cells"]["ram3"]["connections"]["WR_CLK"] = [12]
        with self.assertRaisesRegex(ValueError, "clock"):
            banks(module)

    def test_gate_data_bits(self):
        self.assertEqual(gate_banks(gate_queue()), banks(ram_queue()))
        for fault in ("alias", "init", "clock", "missing"):
            module = gate_queue()
            words = module["netnames"]
            if fault == "alias":
                words["xumi$ram3$0"]["bits"] = words["xumi$ram3$1"]["bits"]
            if fault == "init":
                words["xumi$ram0$0"]["attributes"]["init"] = "0"*32
            if fault == "clock":
                module["cells"]["c3"]["connections"]["C"] = [4]
            if fault == "missing":
                del module["cells"]["c514"]
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                gate_banks(module)

    def test_slot_address(self):
        module = ram_queue()
        module["ports"].update(rd_slot=dict(bits=[3]), wr_slot=dict(bits=[4]))
        slots(module, banks(module), False)
        pins = module["cells"]["ram0"]["connections"]
        pins["RD_ADDR"] = [4]
        with self.assertRaisesRegex(ValueError, "read address"):
            slots(module, banks(module), False)
        pins.update(RD_ADDR=[3], WR_ADDR=[3])
        with self.assertRaisesRegex(ValueError, "write address"):
            slots(module, banks(module), False)

    def test_result_rows(self):
        nodes = {name: dict(clk=[2], rst=[3]) for name in GRAPH["Conv"]}
        ports = dict(clk=[2], rst=[3], launch=[4], a_tile=[5], b_tile=[6], raw_done=[7], commit=[8])
        for n, key in enumerate(("rd_slot", "wr_slot", "rd_mask", "wr_mask", "used", "ready_in"), 9):
            nodes["queue"][key] = ports[key] = [n]
        nodes["queue"].update(launch=[4], a_tile=[5], b_tile=[6])
        nodes["core"].update(start=[4], a_in=[5], b_in=[6], done=[7], c_buf=list(range(512)))
        nodes["back"].update(tile=list(range(512, 1024)))
        for i in range(4):
            part = slice(i*128, (i+1)*128)
            nodes[f"r{i}"].update(update=[8], row=nodes["core"]["c_buf"][part],
                                  total=nodes["back"]["tile"][part])
        module = dict(cells={k: dict(connections=v) for k, v in nodes.items()},
                      ports={k: dict(bits=v) for k, v in ports.items()})
        connections(module)
        nodes["r3"]["total"].reverse()
        with self.assertRaisesRegex(ValueError, "Conv.r3"):
            connections(module)
        nodes["r3"]["total"].reverse()
        nodes["core"]["rst"] = [2]
        with self.assertRaisesRegex(ValueError, "wrong rst"):
            connections(module)

    def test_wide_replay(self):
        pins = dict(rst=1, ready=1)
        outputs = dict(payload=512, valid=1)
        zero = dict(payload=0, valid=0)
        high = dict(payload=1 << 511, valid=1)
        rows = [dict(inputs=dict(rst=1, ready=1), before=None, after=zero),
                dict(inputs=dict(rst=0, ready=0), before=high, after=high)]
        first, second = "0"*513, "1" + "0"*511 + "1"
        case = vectors(pins, outputs, rows)
        compare(case, f"{first}\n{second}\n{second}\nPASS\n")
        with self.assertRaisesRegex(ValueError, "sample 2 before: payload=x"):
            compare(case, f"{first}\nx{second[1:]}\n{second}\nPASS\n")
        with self.assertRaisesRegex(ValueError, "sample 2 after: valid"):
            compare(case, f"{first}\n{second}\n{second[:-1]}0\nPASS\n")
        rows[-1]["before"] = None
        with self.assertRaisesRegex(ValueError, "sample 2"):
            vectors(pins, outputs, rows)
