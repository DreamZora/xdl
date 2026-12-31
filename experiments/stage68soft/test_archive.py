from hashlib import sha256
import json
from unittest import TestCase

from xumi_tools.project.manifest import encoded
from ..evidence import read_json
from ..ram_evidence import RAM_1_1_0
from ..stage66replay import stimulus
from . import HERE, NAMES, canonical, commands, identify, input_hash
from .audit import apply, read_edge


class Archive(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((HERE/"results.json").read_bytes())
        cls.rows, cls.source = stimulus()
        cls.accepted = list(commands(cls.rows))

    def test_mapping_and_reference(self):
        ref = read_json(RAM_1_1_0, "experiments/stage64ram/results.json")
        self.assertEqual(self.data["mapping"], ref["maps"]["gates"]["artifacts"])
        self.assertEqual(self.data["model"], ref["model"])
        self.assertEqual(self.data["source"], self.source)
        self.assertEqual(self.data["input_sha256"], input_hash(self.rows))
        self.assertEqual(len(self.accepted), 405)
        self.assertEqual(self.data["accepted_sha256"], sha256(canonical(self.accepted)).hexdigest())

    def test_commands_and_visibility(self):
        ledger = dict(input_sha256=input_hash(self.rows), accepted=self.accepted, runs={})
        for name, changes, first, outputs, states in (
            ("normal", [], None, 0, 0), ("drop", [390], 402, 48, 13),
            ("repeat", [398], None, 0, 0), ("reset", [338], 390, 8, 12)
        ):
            writes = list(self.accepted)
            if name == "drop":
                writes.remove([390, 255, 23163])
            if name == "repeat":
                writes.append([398, 255, 23163])
            if name == "reset":
                writes.append([338, 255, 3117])
            writes.sort()
            run = self.data["runs"][name]
            ledger["runs"][name] = dict(writes=writes, first_output=first)
            self.assertEqual(run["write_count"], len(writes))
            self.assertEqual(run["writes_sha256"], sha256(canonical(writes)).hexdigest())
            self.assertEqual(run["changed_commands"], changes)
            self.assertEqual(run["first_output"], first)
            self.assertEqual(run["changed_outputs"], outputs)
            self.assertEqual(run["changed_states"], states)
            self.assertEqual(run["first_storage"], changes[0] if states else None)
        self.assertEqual(self.data["ledger"], sha256(encoded(ledger)).hexdigest())

    def test_all_arms_sweep_the_same_words(self):
        runs = self.data["runs"]
        self.assertEqual(set(runs), set(NAMES))
        self.assertEqual(runs["normal"]["outputs_sha256"], runs["repeat"]["outputs_sha256"])
        sweep = b"".join(self.rows[i]["expect"]["observed"].to_bytes(2, "big")
                         for i in range(len(self.rows)-1023, len(self.rows), 4))
        for run in runs.values():
            self.assertEqual(run["sweep"], 256)
            self.assertEqual(run["sweep_sha256"], sha256(sweep).hexdigest())
            self.assertEqual((run["known_bits"], run["cold_bits"]), (722286, 146))
            self.assertEqual(run["edges"], 3088)
            self.assertEqual(run["reads"] + run["holds"] + run["resets"], run["edges"])


class Probe(TestCase):
    def test_physical_pins(self):
        def pins(enable):
            return iter([f"q {enable:064x} 1234 6789 {'0'*1024}"])
        self.assertEqual(read_edge(pins(0), 123, 4660), (None, 0))
        self.assertEqual(read_edge(pins(1 << 17), 123, 4660), ([17, 4660], 0))
        self.assertEqual(read_edge(pins(1 << 255), 123, 4660), ([255, 26505], 0))
        with self.assertRaisesRegex(ValueError, "multiple enabled"):
            read_edge(pins(3), 123, 4660)
        with self.assertRaisesRegex(ValueError, "shared D"):
            read_edge(pins(1), 123, 0)
        with self.assertRaisesRegex(ValueError, "truncated pins"):
            read_edge(iter(["q 0 0 0 0"]), 123, 0)
        old = (1 << 4096)-1
        self.assertEqual(apply(old, [255, 0]), (1 << 4080)-1)

    def test_miswired_registers(self):
        ports = dict(rx_clk=dict(bits=[1]), sample=dict(bits=list(range(2, 18))))
        cells, nets = {}, {}
        for i in range(256):
            bits = [1000+16*i+b for b in range(16)]
            nets[f"xumi$history${i}"] = dict(bits=bits)
            for b, q in enumerate(bits):
                pins = dict(C=[1], E=[100+i], D=[b+2], Q=[q])
                cells[str(q)] = dict(type="SB_DFFE", connections=pins)
        module = dict(ports=ports, cells=cells, netnames=nets)
        self.assertEqual(identify(module)[0][0], "1000")
        pins = cells["1000"]["connections"]
        for key, value, reason in (("C", 7, "storage wiring"), ("D", 3, "storage wiring"),
                                   ("E", 101, "partial enable"), ("Q", 1001, "duplicate")):
            old = pins[key]
            pins[key] = [value]
            with self.assertRaisesRegex(ValueError, reason):
                identify(module)
            pins[key] = old
