"""Check the structural cases that an ordinary DmaPair pin trace can miss."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from .. import INPUTS, OUTPUTS
from . import hardware, suite
from .hardware import FAULTS, buffer_bits, output_cones, replay


def port(direction, bit):
    return dict(direction=direction, bits=[bit])


class PairHardware(unittest.TestCase):
    def setUp(self):
        self.cell = dict(type="$_SDFF_PP0_", connections=dict(C=[1], D=[2], R=[2], Q=[3]))
        invert = dict(type="$_NOT_", connections=dict(A=[3], Y=[4]))
        self.unit = dict(ports=dict(clk=port("input", 1), ack=port("input", 2),
                                   arid=port("output", "0"), awid=port("output", "0"),
                                   busy=port("output", 4)),
                         cells=dict(q=self.cell, invert=invert))

    def test_wrong_id_specialization(self):
        self.assertEqual(output_cones(self.unit, 1), {3})
        with self.assertRaisesRegex(ValueError, "arid"):
            output_cones(self.unit, 2)
        ports = self.unit["ports"]
        ports["arid"]["bits"] = [3]
        with self.assertRaisesRegex(ValueError, "awid"):
            output_cones(self.unit, 2)
        ports["awid"]["bits"] = [4]
        self.assertEqual(output_cones(self.unit, 2), {3})
        with self.assertRaisesRegex(ValueError, "arid"):
            output_cones(self.unit, 1)

    def test_alias_and_combinational_paths(self):
        for bits in (self.unit["ports"]["busy"]["bits"],
                     self.unit["cells"]["invert"]["connections"]["A"]):
            original, = bits
            bits[0] = 2
            with self.assertRaisesRegex(ValueError, "ack -> busy"):
                output_cones(self.unit, 1)
            bits[0] = original
        self.unit["ports"]["busy"]["bits"] = ["x"]
        with self.assertRaisesRegex(ValueError, "unaccounted driver"):
            output_cones(self.unit, 1)

    def test_asynchronous_or_wrong_clock(self):
        self.cell["connections"]["C"] = [2]
        with self.assertRaisesRegex(ValueError, "clock"):
            output_cones(self.unit, 1)
        self.cell["connections"]["C"] = [1]
        self.cell["type"] = "$_DFF_PP0_"
        with self.assertRaisesRegex(ValueError, "state"):
            output_cones(self.unit, 1)

    def test_buffer_bits(self):
        state = set(range(256))
        names = {}
        for slot, base in (("a", 0), ("b", 128)):
            for beat in range(4):
                index = base + beat * 32
                names[f"{slot}{beat}"] = dict(bits=list(range(index, index+32)))
        self.assertEqual(buffer_bits(dict(netnames=names), state), 256)
        for replacement in (0, 254, 256):
            broken = deepcopy(names)
            broken["b3"]["bits"][-1] = replacement
            with self.assertRaisesRegex(ValueError, "b3"):
                buffer_bits(dict(netnames=broken), state)

    def test_fault_inputs_and_rejection(self):
        for ids in (1, 2):
            rows = suite(ids)
            for _, _, (sample, phase, pin, expected, actual) in FAULTS.values():
                _, after, before = rows[sample-1]
                self.assertEqual((before if phase == "before" else after)[pin], expected)
                self.assertNotEqual(expected, actual)

        # A tool failure must stop the run and leave the original source intact.
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            source = work / "DmaPair.xdl"
            original = "\n".join(old for old, _, _ in FAULTS.values())
            source.write_text(original)
            with patch.object(hardware, "invoke", side_effect=TimeoutError("aborted")):
                with self.assertRaisesRegex(RuntimeError, "rlast_during_ar sv: aborted"):
                    hardware.mutations(work, [], None, 2)
            self.assertEqual(source.read_text(), original)

    def test_bad_requests_stop_before_export(self):
        zero = dict.fromkeys(OUTPUTS, 0)
        pins = dict.fromkeys(INPUTS, 0)
        with self.assertRaisesRegex(ValueError, "IDS"):
            replay(Path("unused"), 3, [])
        for bad in ([], [(pins, zero, zero)], [(pins | dict(rst=1), zero, {})],
                    [(pins | dict(rst=1), zero | dict(awid=2), zero)]):
            with self.assertRaises(ValueError):
                replay(Path("unused"), 2, bad)
