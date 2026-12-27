"""Offline checks for the R8 migration archive and the independent persistence contract."""
from hashlib import sha256
import json
from pathlib import Path
from struct import pack_into
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from ..r8 import firmware
from ..stage7d.measure import digest
from . import audit, hardware, project, verify
from .project import HERE, EVENT, PINS
from .stimulus import CASES, CUTS, Stimulus, pack, trace_digest


class Migration(TestCase):
    def test_raw_conversion_cannot_change_synthesis(self):
        for target in ("gates", "rtlil"):
            with self.subTest(target=target), TemporaryDirectory() as name:
                root = Path(name)
                with patch.object(hardware, "run") as yosys:
                    # Stop just after the two calls. The mock produces no mapped netlist.
                    with self.assertRaises(FileNotFoundError):
                        hardware.synth(root, "dut.il", target, True)
                    convert, synth = [call.args[-1] for call in yosys.call_args_list]
                    self.assertIn("write_verilog -noattr raw.v", convert)
                    self.assertNotIn("synth -flatten", convert)
                    self.assertNotIn("raw.v", synth)
                    yosys.reset_mock()
                    with self.assertRaises(FileNotFoundError):
                        hardware.synth(root, "dut.il", target, False)
                    yosys.assert_called_once()
                    control = yosys.call_args.args[-1]
                    self.assertEqual(synth.split("write_json")[0], control.split("write_json")[0])

    def test_shared_inputs(self):
        with TemporaryDirectory() as temp:
            work = Path(temp)
            paths = {}
            for mode in ("handoff", "off"):
                a = project.flat(work, mode, True)
                b = project.libraries(work/"source", mode, a)
                self.assertNotIn("--lib", b.args)
                paths[mode] = set(b.args[2:-4:2])
            self.assertEqual(len(paths["off"] & paths["handoff"]), 6)
            self.assertIn("import soc.cpu.ops as Ops",
                          (work/"source/lib/soc/cpu/core/PipeCore32.xdl").read_text())
        self.assertEqual(digest(project.IMAGE), project.SHA)

    def test_reject_private_dependency(self):
        with self.assertRaisesRegex(ValueError, "private boundary"):
            project.qualify("DmaSoc", "inst line = CacheLine()")

    def test_metadata_does_not_mask_logic(self):
        left = '  attribute \\src "Decode32.xdl:2.8-2.16"\nmodule \\Decode32'
        right = '  attribute \\src "lib/moved.xdl:4.8-4.16"\nmodule \\soc$cpu$ops$$Decode32'
        self.assertEqual(verify.canonical(left), verify.canonical(right))
        self.assertNotEqual(verify.canonical(left), verify.canonical(right+"\n  wire width 1 \\q"))

    def test_replay_rejects_unknown_or_truncated(self):
        row = "0"*sum(PINS.values())
        with self.assertRaisesRegex(ValueError, "uart_tx"):
            hardware.compare("test", [row], "x"+row[1:]+"\nPASS\n")
        with self.assertRaisesRegex(ValueError, "incomplete"):
            hardware.compare("test", [row], "PASS\n")

    def test_archive(self):
        doc = json.loads((HERE/"results.json").read_bytes())
        self.assertEqual(set(doc["cases"]), {c.name for c in CASES})
        for case in CASES:
            s = Stimulus(case)
            result = doc["cases"][case.name]
            self.assertEqual(trace_digest(pack(EVENT, s.events)), result["inputs_sha256"])
            self.assertEqual(len(s.events), result["events"])
            self.assertEqual(len(result["loads"]), 8)
            self.assertEqual(len(result["stores"]), 4)
            ram = bytearray(firmware.data())
            for i in range(case.retained):
                pack_into("<I", ram, 64+4*i, audit.NEW[i])
            self.assertEqual(sha256(ram).hexdigest(), result["ram_sha256"])
            if case.external:
                self.assertEqual(result["cut"], CUTS[case.retained])
                self.assertEqual(len(result["b_taken"]), min(case.retained, 3))
                self.assertEqual(result["retired"][0], 25)
        self.assertEqual(set(doc["hardware"]), set(hardware.FILES))
        expected = {c.name: len(Stimulus(c).events) for c in CASES if c.mode == "handoff"}
        for record in doc["hardware"].values():
            self.assertEqual(record["raw"], expected)
            self.assertEqual(record["mapped"], expected)
            self.assertEqual(record["old"], record.get("short", record["new"]))

    def test_package_scope(self):
        work = json.loads((HERE/"workspace.json").read_bytes())
        for family in ("original", "dirty"):
            got = work["faults"][family]
            self.assertEqual(got["private_cache"], "E_LOCK")
            self.assertEqual(got["shared_alu"], dict(off="E_LOCK", handoff="E_LOCK"))
            self.assertEqual(got["version"], "E_PACKAGE")
            self.assertEqual(got["borrowed"], "E_IMPORT")
            for mode in ("off", "handoff"):
                entry = work["layouts"][f"{family}/{mode}"]
                self.assertEqual(entry["args"].count("--library"), 5 + int(mode == "handoff"))
                self.assertEqual(entry["args"].count("--lib"), 4)
