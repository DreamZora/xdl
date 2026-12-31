"""Fault injection on the structures that a firmware trace cannot fully exercise."""
import unittest

from ...interconnect.generate import FORWARD, REVERSE
from .structure import DEPTH, WIDTH, array, gate_rom, gate_words, links

IMAGE = b"".join(i.to_bytes(4, "little") for i in range(DEPTH))


class Structure(unittest.TestCase):
    def test_collected(self):
        init = "".join(f"{i:032b}" for i in reversed(range(DEPTH)))
        params = dict(INIT=init, SIZE="100000000", WIDTH="100000", ABITS="1000", OFFSET="0",
                      RD_PORTS="1", WR_PORTS="1", RD_CLK_ENABLE="0", WR_CLK_ENABLE="1",
                      WR_CLK_POLARITY="1")
        pins = dict(WR_CLK=[5])
        cell = dict(type="$mem_v2", parameters=params, connections=pins)
        module = dict(ports=dict(clk=dict(bits=[5])), cells=dict(bank=cell))
        array(module, "ram", IMAGE, 1)
        for key, wrong in (("WR_PORTS", "10"), ("RD_CLK_ENABLE", "1"), ("WR_CLK_POLARITY", "0"),
                           ("INIT", init[::-1]), ("INIT", "x" + init[1:])):
            with self.subTest(key=key), self.assertRaises(ValueError):
                cell["parameters"] = params | {key: wrong}
                array(module, "ram", IMAGE, 1)
        cell["parameters"] = params
        pins["WR_CLK"] = [6]
        with self.assertRaisesRegex(ValueError, "wrong write clock"):
            array(module, "ram", IMAGE, 1)

    def test_gate_rom_endianness(self):
        nets = {f"xumi$cells${a}": dict(bits=list(f"{a:032b}"[::-1])) for a in range(DEPTH)}
        gate_rom(dict(netnames=nets), IMAGE)
        nets["xumi$cells$255"]["bits"].reverse()
        with self.assertRaisesRegex(ValueError, "constant at 255"):
            gate_rom(dict(netnames=nets), IMAGE)

    def test_distinct_rows(self):
        cells = {i: dict(type="$_DFFE_PP_", connections=dict(C=[2], Q=[3+i]))
                 for i in range(WIDTH * DEPTH)}
        nets = {f"xumi$cells${a}": dict(bits=list(range(3+a*WIDTH, 3+(a+1)*WIDTH)),
                                      attributes=dict(init=f"{a:032b}")) for a in range(DEPTH)}
        module = dict(cells=cells, netnames=nets, ports=dict(clk=dict(bits=[2])))
        gate_words(module, IMAGE)
        nets["xumi$cells$255"]["bits"] = nets["xumi$cells$0"]["bits"]
        with self.assertRaisesRegex(ValueError, "missing row at 255"):
            gate_words(module, IMAGE)

    def test_swapped_bus(self):
        control = dict(clk=[1], rst=[2], scan=[3], scan_addr=list(range(4, 12)))
        board, cells = {}, {}
        ports = {k: dict(bits=v) for k, v in control.items()}
        for n, unit, port in ((0, "boot", "probe_rom"), (1, "scratch", "probe_ram")):
            pins = control | dict(probe=[1000+n])
            ports[port] = dict(bits=pins["probe"])
            for i, (field, width) in enumerate((FORWARD | REVERSE).items()):
                start = 10000 + 1000*n + 40*i
                pins[field] = board[f"s{n}_{field}"] = list(range(start, start + width))
                ports[f"s{n}_{field}"] = dict(bits=pins[field])
            cells[unit] = dict(connections=pins)
        cells["board"] = dict(connections=board)
        top = dict(ports=ports, cells=cells)
        links(top)
        cells["scratch"]["connections"]["awprot"] = board["s0_awprot"]
        with self.assertRaisesRegex(ValueError, "scratch.awprot"):
            links(top)
