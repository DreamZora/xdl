"""The project manifest, connection names and module roles are independent oracles."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..axi_lite.protocol import structural_ports
from .model import DEVICE, MASTER
from .replay import CASES, check_map, design, prepare, vectors


class Projects(unittest.TestCase):
    def test_ports_and_header_for_each_configuration(self):
        for name in CASES:
            with self.subTest(name=name), TemporaryDirectory() as tmp:
                folder = Path(tmp)
                args, files = prepare(folder, name)
                ports, graph, _ = design(name)
                self.assertEqual(args[0], ports.name + ".xdl")
                self.assertEqual(set(files), {symbol.split("$")[0]+".xdl" for symbol in graph})
                rows, _ = vectors(name)
                self.assertEqual(rows[0][0].keys() | {"clk"}, ports.inputs.keys())
                self.assertEqual(rows[0][1].keys(), ports.outputs.keys())
                project = json.loads((folder / "project.json").read_text())
                header = (folder / "addresses.h").read_text()
                with self.assertRaisesRegex(ValueError, "firmware"):
                    check_map(name, project, header.replace("16u", "32u"))
                project["windows"][0]["base"] += 1
                with self.assertRaisesRegex(ValueError, "project map"):
                    check_map(name, project, header)

    def test_no_combinational_path_even_between_distinct_interfaces(self):
        pins = {}
        n = 2
        for prefix, inputs, outputs in (("m0_", MASTER, DEVICE), ("s0_", DEVICE, MASTER)):
            for name, width in (inputs | outputs).items():
                pins[prefix+name] = dict(bits=list(range(n, n+width)),
                                         direction="input" if name in inputs else "output")
                n += width
        module = dict(ports=pins, cells={})
        links = {"m0_": False, "s0_": True}
        self.assertEqual(structural_ports(module, links)["paths"], 0)
        pins["s0_wdata"]["bits"][15] = pins["m0_awaddr"]["bits"][7]
        with self.assertRaisesRegex(ValueError, "m0_awaddr.*s0_wdata"):
            structural_ports(module, links)
