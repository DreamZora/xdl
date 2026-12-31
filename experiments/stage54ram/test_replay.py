"""Challenge single-block attribution and validate the relocated archive offline."""
import json
import unittest

from extensions.ice40.io import adapter
from extensions.ice40.ram.audit import inspect
from xdl_tools import iceio
from xdl_tools.extensions import resolve
from ..evidence import read_json, snapshot
from ..ram_evidence import RAM_1_0_0, RAM_1_1_0, RAM_1_1_1
from ..stage33b.__main__ import digest
from ..stage36a.audit import expected_init
from ..stage36a.oracle import image
from ..stage52ram import CASES
from ..stage53io import LEGACY, NATIVE
from . import HERE, IO, PACKAGES, RAM


def fixture():
    params = {k: f"{v:0256b}" for k,v in expected_init(False).items()}
    params.update(READ_MODE="00", WRITE_MODE="00")
    pins = dict(RCLK=[2], WCLK=[2], RE=["1"], WE=["1"], RCLKE=[3], WCLKE=[4],
                RADDR=list(range(5,16)), WADDR=list(range(16,27)), MASK=list(range(27,43)),
                WDATA=list(range(43,59)), RDATA=list(range(59,75)))
    directions = {p:"input" for p in pins}
    directions["RDATA"] = "output"
    return dict(type="SB_RAM40_4K", parameters=params, connections=pins, port_directions=directions)


class Audit(unittest.TestCase):
    def test_image_and_unknowns(self):
        cell = fixture()
        net = {"cells": {"different.name":cell}}
        self.assertEqual(inspect(net, image())["known_bits"], 4096)
        with self.assertRaisesRegex(ValueError, "row=173 bit=11"):
            inspect(net, image(True))
        cell["parameters"]["INIT_0"] = "x"*256
        result = inspect(net)
        self.assertEqual(result["known_bits"], 3840)
        self.assertFalse(result["image_checked"])
        with self.assertRaisesRegex(ValueError, r"INIT_0\[0\] row=0 bit=0"):
            inspect(net, image())

    def test_bad_ports_clock_and_modes(self):
        for section, field, value in (
                ("connections", "RDATA", [7]*16), ("connections", "WCLK", [8]),
                ("connections", "MASK", [1]*15), ("port_directions", "WDATA", "output"),
                ("parameters", "READ_MODE", "01"), ("parameters", "WRITE_MODE", "01")):
            cell = fixture()
            cell[section][field] = value
            with self.assertRaises(ValueError):
                inspect({"cells":{"block":cell}})
        with self.assertRaisesRegex(ValueError, "one memory block"):
            inspect({"cells":{"a":fixture(), "b":fixture()}})


class Delivery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = read_json(RAM_1_1_1, "experiments/stage54ram/results.json")

    def test_archived_locks_and_sources(self):
        inputs = ("stage52mapping", "stage52ram", "stage53io")
        paths = ["extensions/ice40/io", "extensions/ice40/ram", "experiments/stage52mapping/hx1k.toml"]
        paths.extend(f"experiments/{name}/results.json" for name in inputs)
        for version, revision in (("1.0.0", RAM_1_0_0), ("1.1.0", RAM_1_1_0), ("1.1.1", RAM_1_1_1)):
            with self.subTest(version=version), snapshot(revision, *paths) as tree:
                record = read_json(revision, "experiments/stage54ram/results.json")
                # Recreate the original relocation, including the lock's relative paths.
                for folder, destination in (("io", IO), ("ram", RAM)):
                    (tree/destination).parent.mkdir()
                    (tree/"extensions/ice40"/folder).rename(tree/destination)
                lock = resolve((IO, RAM), base=tree).lock()
                self.assertEqual(lock["packages"]["ice40.ram"]["version"], version)
                self.assertEqual(lock, record["extensions"])
                self.assertEqual((tree/RAM/"hx1k.toml").read_bytes(),
                                 (tree/"experiments/stage52mapping/hx1k.toml").read_bytes())
                self.assertEqual(record["sources"], {
                    name: digest(tree/"experiments"/name/"results.json") for name in inputs
                })

    def test_current_package_and_shim(self):
        self.assertEqual(json.loads((HERE/"results.json").read_bytes()), self.data)
        self.assertIs(iceio.replay, adapter.replay)
        self.assertEqual(iceio.PIN, PACKAGES/"io"/"pin.v")
        packages = self.data["extensions"]["packages"]
        current = resolve(("io", "ram"), base=PACKAGES).lock()["packages"]
        self.assertEqual(set(current), {"ice40.io", "ice40.ram"})
        for name, pkg in packages.items():
            self.assertEqual(current[name]["version"], pkg["version"])
            self.assertEqual(current[name]["files"], pkg["files"])
        self.assertEqual((PACKAGES/"ram"/"hx1k.toml").read_bytes(),
                         (HERE.parent/"stage52mapping"/"hx1k.toml").read_bytes())
        for name, checksum in self.data["sources"].items():
            self.assertEqual(digest(HERE.parent/name/"results.json"), checksum)

    def test_cold_cases_and_rejections(self):
        self.assertEqual(set(self.data["io"]), {key for _,_,key in CASES})
        for depth, _, key in CASES:
            names = {f"{group}/{mode}" for group in ("base", "extra") for mode in (NATIVE, LEGACY)}
            self.assertEqual(set(self.data["io"][key]), names | {"fault/"+NATIVE})
            self.assertEqual(self.data["ram"][key], 4096 if depth == 256 else "expected one memory block")
        mapping = self.data["mapping"]
        self.assertEqual(mapping["audit"]["known_bits"], 4096)
        self.assertEqual(mapping["audit"]["source_binding"], "not_checked")
        ref = read_json(RAM_1_1_1, "experiments/stage52mapping/results.json")["cases"]
        for name in ("ram-hard", "ram-logic"):
            self.assertEqual(mapping[name]["trace"], ref[name]["replay"]["sha256"])
            self.assertEqual(mapping[name]["netlist"], ref[name]["artifacts"]["mapped.v"])
        self.assertEqual(set(mapping["rejected"]), {"--target", "--req", "wrong_init", "logic",
                                                   "profile", "probe", "256_forward_sv", "512_manual_sv"})
