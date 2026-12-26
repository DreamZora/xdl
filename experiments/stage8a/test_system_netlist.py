"""Accept only unambiguous local net IDs at every MCU hierarchy transition."""
from types import SimpleNamespace
import unittest

from .system_netlist import inventory, wiring


def modules():
    units, name = {}, "Mcu"
    for n, (site, target) in enumerate(zip(("soc", "core", "cpu", "csr"), ("A", "B", "C", "D"))):
        pins = {}
        bit = 20+n
        for field in ("msip", "mtip", "meip", "mtval", "mcause", "mepc"):
            width = 1 if field in ("msip", "mtip", "meip") else 32
            pins[field] = list(range(bit, bit+width))
            bit += width
        units[name] = dict(ports={k: dict(bits=v[:]) for k, v in pins.items()},
                           cells={site: dict(type=target, connections=pins)})
        name = target
    units[name] = {}
    units["Mcu"]["ports"]["gpio_in"] = dict(bits=[2])
    units["Mcu"]["cells"].update(
        uart=dict(connections=dict(uart_irq=[1])),
        spi=dict(connections=dict(spi_irq=[3])),
        i2c=dict(connections=dict(i2c_irq=[4])),
        soft=dict(connections=dict(msip=[20])),
        timebase=dict(connections=dict(mtip=[21])),
        controller=dict(connections=dict(meip=[22], sources=[1, 2, 3, 4] + ["0"]*28)))
    return units


class Netlist(unittest.TestCase):
    def test_hidden_source_swap(self):
        design = modules()
        self.assertEqual(wiring(design)["endpoint"], "Mcu.soc.core.cpu.csr")
        design["Mcu"]["cells"]["controller"]["connections"]["sources"][2:4] = [4, 3]
        with self.assertRaisesRegex(ValueError, r"sources\[2\] expected spi.spi_irq"):
            wiring(design)

    def test_bit_order_and_loss(self):
        for pin in ("mtval", "mcause", "mepc"):
            design = modules()
            design["C"]["cells"]["csr"]["connections"][pin].reverse()
            with self.assertRaisesRegex(ValueError, f"cpu.csr.{pin}"):
                wiring(design)
        design = modules()
        design["A"]["cells"]["core"]["connections"]["msip"] = ["0"]
        with self.assertRaisesRegex(ValueError, "soc.core.msip"):
            wiring(design)

    def test_per_instance_state(self):
        graph = {"Mcu": {"a": "Bit", "b": "Bit"}, "Bit": {}}
        case = SimpleNamespace(name="traps", design=(SimpleNamespace(inputs={}, outputs={}), graph, {}),
                               baseline=dict(children=2, counts=dict(copies=dict(Mcu=1, Bit=2),
                                                                    register_bits=2)))
        cell = dict(type="$_SDFF_PP0_", connections=dict(Q=[2]))
        design = dict(Mcu=dict(ports={}, cells={k: dict(type="Bit") for k in "ab"}),
                      Bit=dict(cells=dict(data=cell)))
        self.assertEqual(inventory(design, case, "gates")["raw_state_bits"], 2)
        cell["type"] = "$sdff"
        with self.assertRaisesRegex(ValueError, "unsupported cells"):
            inventory(design, case, "gates")
        design["Bit"]["cells"].clear()
        with self.assertRaisesRegex(ValueError, "lost state"):
            inventory(design, case, "gates")
