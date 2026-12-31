"""Offline checks, including the invalid-output and ready-path negative controls."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from ...stage5.runner import edit
from ...stage6a.oracle import vectors_text
from .cases import HERE, chain_suite, experiment
from .trial import FORMATS, boundary, footprint, metrics


def vector_hash(rows):
    return sha256(vectors_text(SimpleNamespace(vectors=rows)).encode()).hexdigest()


class ElasticTrials(unittest.TestCase):
    def test_seed_and_extended_chain(self):
        rows, stats = chain_suite()
        first = HERE.parents[1] / "round1/generate/results.json"
        design = json.loads(first.read_text())["chain"]["design"]
        self.assertEqual(vector_hash(rows[:9]), design["vectors_sha256"])
        self.assertEqual(stats, dict(accepted=8, delivered=5, cancelled=3,
                                     blocked_outputs=2, latency=3))
        self.assertEqual(rows[13][2], dict(ready_in=1, valid_out=1, data_out=0))
        self.assertEqual(rows[13][1], dict(ready_in=1, valid_out=0, data_out=0))
        self.assertEqual(rows[-1][2], dict(ready_in=1, valid_out=1, data_out=0))

    def test_zero_masks_are_observable_when_invalid(self):
        with TemporaryDirectory() as tmp:
            for top in ("FixedPipe", "Chain"):
                spec, rows, _ = experiment(Path(tmp), top, True)
                n, phase, pin, want, stale = spec.FAULTS["stale"][-1]
                self.assertEqual(phase, "after")
                before, after = rows[n-1][2], rows[n-1][1]
                self.assertEqual((before["valid_out"], before[pin]), (1, stale))
                self.assertEqual((after["valid_out"], after[pin]), (0, want))
                boundary(Path(tmp), spec, top)
                self.assertEqual(spec.FAULTS["unmasked"][-1], (n, phase, pin, want, stale))

    def test_reverse_path_stops_at_registers(self):
        module = dict(ports=dict(ready_out=dict(bits=[3]), ready_in=dict(bits=[5])),
                      cells=dict(a=dict(type="$_SDFF_PP0_", connections=dict(D=[3], Q=[4])),
                                 b=dict(type="$_OR_", connections=dict(A=[3], B=[4], Y=[5])),
                                 c=dict(type="$scopeinfo")))
        report = metrics(module)
        self.assertEqual((report["ready_depth"], report["combinational"]), (1, 1))
        module["cells"]["b"]["connections"]["A"] = ["0"]
        with self.assertRaisesRegex(ValueError, "backpressure"):
            metrics(module)

    def test_rebuild_sources_and_check_archive(self):
        archive = json.loads((HERE / "results.json").read_text())
        self.assertFalse(archive["quick"])
        self.assertEqual(set(archive["engines"]), {"orc", "interpreter"})
        self.assertEqual(set(archive["projects"]), {"Chain", "FixedPipe"})
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            for top, project in archive["projects"].items():
                explicit = experiment(work, top, False)[0].SOURCES[0].read_bytes().splitlines()
                self.assertEqual(set(project), {"explicit", "library", "boundary"})
                for mode, result in project.items():
                    spec, rows, counts = experiment(work, top, mode != "explicit")
                    if mode == "boundary":
                        boundary(work, spec, top)
                    for source in spec.SOURCES:
                        (work / source.name).write_bytes(source.read_bytes())
                    observed = footprint(work, spec, top, explicit)
                    # Line counts and digests are indexed by the original source filenames.
                    for field in ("lines", "sha256"):
                        observed[field] = {Path(k).with_suffix(".xdl").name: v for k, v in observed[field].items()}
                    self.assertEqual(result["source"], observed)
                    self.assertEqual(result["samples"], len(rows))
                    self.assertEqual(result["coverage"], counts)
                    self.assertEqual(result["vectors_sha256"], vector_hash(rows))
                    self.assertEqual(result["mapping"]["sources"], result["source"]["sha256"])
                    self.assertEqual(set(result["hardware"]), set(FORMATS))
                    for target, stats in result["hardware"].items():
                        self.assertEqual(stats["ready_depth"], 3)
                        self.assertEqual(stats["flops"], 27 if top == "Chain" else 86)
                        self.assertEqual(stats["cells"], stats["flops"] + stats["combinational"]
                                         + stats["metadata"])
                    self.assertEqual(set(spec.FAULTS), set(result["faults"]))
                    for name, (file, old, new, expected) in spec.FAULTS.items():
                        text = (work / file).read_text()
                        self.assertNotEqual(edit(text, old, new), text)
                        fault = result["faults"][name]
                        self.assertEqual(fault["line"], 1 + text[:text.index(old)].count("\n"))
                        self.assertEqual(fault["first_difference"], list(expected))
                        self.assertEqual(set(fault["hardware"]), set(FORMATS))
