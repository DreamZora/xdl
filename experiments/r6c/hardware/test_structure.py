"""Check association and ordering even on rarely toggled pins."""
from copy import deepcopy
import unittest

from .. import MASTER, SLAVE
from .structure import CONTROL, LOCAL, links, size


def project():
    ports = {pin: dict(bits=[i]) for i, pin in enumerate(
        ("clk", "rst", "scan", "scan_addr", "probe_rom", "probe_ram"), 1)}
    nodes = {key: {pin: ports[pin]["bits"] for pin in ("clk", "rst")}
             for key in ("boot", "shared", "cpu", "control", "dma", "bridge")}
    for unit, probe in (("boot", "probe_rom"), ("shared", "probe_ram")):
        nodes[unit].update(scan=[3], scan_addr=[4], probe=ports[probe]["bits"])
    for i, pin in enumerate(MASTER | SLAVE, 10):
        nodes["dma"][pin] = nodes["shared"]["d_"+pin] = [i, 100+i]
    for i, pin in enumerate(CONTROL, 50):
        nodes["dma"][pin] = nodes["control"][pin] = [i]
    for i, pin in enumerate(LOCAL, 70):
        nodes["cpu"][pin] = nodes["bridge"][pin] = [i]
    nodes["cpu"].update(wdata=[90], rdata=[91], meip=[92])
    nodes["bridge"].update(req_data=[90], rsp_data=[91])
    nodes["dma"]["irq"] = [92]
    ports.update(rd_data=dict(bits=[93]), mem_rd_data=dict(bits=[94]))
    nodes["cpu"]["rd_data"] = [93]
    nodes["shared"]["rd_data"] = [94]
    return (dict(ports=ports, cells={k: dict(connections=v) for k, v in nodes.items()}),
            dict(ports=dict(meip=dict(bits=[19])), cells=dict(csr=dict(connections=dict(meip=[19])))))


class Connections(unittest.TestCase):
    def test_irqs_strobes_and_controls(self):
        top, cpu = project()
        links(top, cpu)
        for unit, pin in (("boot", "probe"), ("shared", "scan_addr"), ("cpu", "meip"),
                          ("control", "start"), ("bridge", "rsp_data"), ("shared", "d_wstrb")):
            bad = deepcopy(top)
            bad["cells"][unit]["connections"][pin] = [0]
            with self.subTest(unit=unit, pin=pin), self.assertRaises(ValueError):
                links(bad, cpu)
        cpu["cells"]["csr"]["connections"]["meip"] = [92]
        with self.assertRaises(ValueError):
            links(top, cpu)

    def test_bank_lane_order(self):
        top, cpu = project()
        pins = top["cells"]["shared"]["connections"]
        pins["d_wdata"] = pins["d_wdata"][::-1]
        with self.assertRaisesRegex(ValueError, "wdata"):
            links(top, cpu)

    def test_cpu_and_shared_ram_must_not_share_an_observer(self):
        top, cpu = project()
        top["cells"]["cpu"]["connections"]["rd_data"] = [94]
        top["ports"]["rd_data"]["bits"] = [94]
        with self.assertRaisesRegex(ValueError, "share a probe"):
            links(top, cpu)

    def test_expanded_instance_count(self):
        graph = {"DmaSoc": dict(a="A", b="A"), "A": dict(child="B"), "B": {}}
        self.assertEqual(size(graph), dict(definitions=3, children=4))
