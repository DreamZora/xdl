"""Keep the alternate binding on the evidence-backed implementation."""
from pathlib import Path
from unittest import TestCase

from experiments.legacy_release import ROOT as V1


class Library(TestCase):
    def test_alternate_count_preserves_public_surface_and_evidence(self):
        trial = V1 / "stdlib/native"
        old = (V1 / "stdlib/std/coding.xdl").read_text()
        expected = old.replace('from "', 'from "../std/')
        for module in ("XCount8.xdl", "XPopCount.xdl"):
            expected = expected.replace("../std/" + module, module)
            source = Path("experiments/stage52public/library") / Path(module).with_suffix(".xum")
            self.assertEqual((trial / module).read_bytes(), source.read_bytes())
        self.assertEqual((trial / "coding.xdl").read_text(), expected)
        self.assertEqual((V1 / "examples/native/CountTop.xdl").read_bytes(),
                         Path("experiments/stage52public/library/CountTop.xum").read_bytes())
