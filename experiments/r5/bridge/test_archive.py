"""Recreate the archived manifest without a compiler or external packages."""
from hashlib import sha256
import json
from pathlib import Path
import unittest

from ...baselines.runner import FORMATS, interface
from ...stage6a.oracle import vectors_text
from ...syntax.verify_rtl import ROOT
from . import SOURCES, coverage, suite
from .__main__ import FAULTS
from .. import bridge


class Manifest(unittest.TestCase):
    def test_archive(self):
        archive = json.loads(Path(__file__).with_name("results.json").read_text())
        source, = [ROOT / p for p in SOURCES]
        rows = suite()
        stimulus = vectors_text(interface(bridge, rows)).encode()
        self.assertEqual(archive["samples"], len(rows))
        self.assertEqual(archive["counts"], coverage(rows))
        self.assertEqual(archive["vectors_sha256"], sha256(stimulus).hexdigest())
        self.assertEqual(archive["mapping"]["sources"], {source.name: sha256(source.read_bytes()).hexdigest()})
        self.assertEqual((archive["mapping"]["registers"], archive["mapping"]["state_bits"]), (7, 71))
        self.assertEqual(set(archive["engines"]), {"interpreter", "orc"})
        self.assertEqual(set(archive["faults"]), set(FAULTS))
        for result in (archive, *archive["faults"].values()):
            self.assertEqual(set(result["hardware"]), set(FORMATS))
            for hw in result["hardware"].values():
                self.assertGreater(hw["cells"], hw["flops"])
                self.assertGreater(hw["flops"], 0)
                self.assertGreater(hw["bytes"], 0)
                self.assertRegex(hw["sha256"], "^[0-9a-f]{64}$")
        text = source.read_text()
        for name, (old, _, expected) in FAULTS.items():
            fault = archive["faults"][name]
            self.assertEqual(fault["source"], source.name)
            self.assertEqual(text.count(old), 1)
            self.assertEqual(fault["line"], 1 + text[:text.index(old)].count("\n"))
            self.assertEqual(tuple(fault["first_difference"]), expected)
            sample, phase, pin, want, got = expected
            self.assertEqual(rows[sample-1][2 if phase == "before" else 1][pin], want)
            self.assertNotEqual(want, got)
            self.assertIn("drive " + pin + " =", text.splitlines()[fault["diagnostic"][0]-1])
