from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import unittest
from unittest.mock import patch

from ..stage6a.oracle import vectors_text
from ..syntax.verify_rtl import ToolFailure
from .__main__ import interface, rtl_check, stages
from .oracle import INPUTS, OUTPUTS, chain


class MacContract(unittest.TestCase):
    def test_fixed_stimuli_and_observations(self):
        expected = {
            "Mul8": (65536, "a39d6143d18b2daf3ffd3355a66c998a22498b1fc193173cd165d0bd2dabebf3"),
            "Mac1": (4096, "1f84fa7cc12575f67e71dccbe39da4d14ef8ab44de8b936a2681a3e52e318371"),
            "Mac2": (4096, "148eeb3f9ee5868289b1ba442e47bcb8dfc29b4f49aa4414912ba65fe0baee1d"),
        }
        actual = {}
        for stage in stages():
            case = interface(*stage)
            trace = vectors_text(case).encode()
            actual[case.name] = (len(case.vectors), sha256(trace).hexdigest())
        self.assertEqual(expected, actual)

    def test_tool_failure_does_not_count_as_detection(self):
        case = interface("Mac2", INPUTS, OUTPUTS, chain())
        with TemporaryDirectory() as tmp, patch("experiments.mac.__main__.write_dut"), \
                patch("experiments.mac.__main__.simulate") as sim:
            sim.side_effect = ToolFailure(subprocess.CompletedProcess(["vvp"], 1, "unknown error"))
            with self.assertRaises(ToolFailure):
                rtl_check(Path(tmp), "", "v", case, (2, "act1", 3))
            sim.side_effect = None
            with self.assertRaisesRegex(ValueError, "missed"):
                rtl_check(Path(tmp), "", "v", case, (2, "act1", 3))
