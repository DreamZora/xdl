"""Correlate the arithmetic replay evidence with the previous independent oracle."""
import json
from tempfile import TemporaryDirectory
from unittest import TestCase
from pathlib import Path

from ..evidence import read_json
from .__main__ import HERE, REVISION, SOURCES, MODEL, PACKAGE, ROWS, digest, prepare, stage_sources


class Archive(TestCase):
    def test_mapping_and_inputs(self):
        report = json.loads((HERE/"results.json").read_bytes())
        self.assertEqual(report, read_json(REVISION, "experiments/stage60/results.json"))
        previous = read_json(REVISION, "experiments/stage59external/results.json")
        self.assertEqual(report["package"], digest(PACKAGE/"package.toml"))
        self.assertEqual(report["cases"].keys(), previous["cases"].keys())
        with TemporaryDirectory() as tmp:
            inputs = Path(tmp) / "inputs"
            stage_sources(inputs)
            self.assertEqual({str(p.relative_to(inputs)) for p in inputs.rglob("*.xdl")},
                             {"examples/stage59/Product.xdl", "experiments/stage59packed/Product.xdl"})
            for depth in (2, 3):
                for mode in (1, 2):
                    dest = Path(tmp) / f"{depth}-{mode}"
                    prepare(dest, mode == 2, depth)
                    plan = digest(dest / "plan.json")
                    trace = digest(dest / "events.jsonl")
                    for name, source in SOURCES.items():
                        case = f"{name}-{mode}-{depth}"
                        current, prior = report["cases"][case], previous["cases"][case]
                        self.assertEqual(current["source"], digest(inputs / source))
                        self.assertEqual(current["script"], prior["script"])
                        row = current["replay"]
                        self.assertEqual(row["status"], "passed")
                        self.assertEqual(row["cells"], prior["device"]["mapped"]["cells"])
                        self.assertEqual(row["inputs"]["contract"], plan)
                        self.assertEqual(row["inputs"]["vectors"], trace)
                        self.assertEqual(row["model"]["files"], {"cells_sim.v": MODEL})
                        self.assertEqual(row["checked"], prior["device"]["mapped"]["observations"])
                        self.assertEqual(row["events"], row["checked"] + 1)
                        self.assertEqual(row["clocks"], {"clk": {"edge": "rising", "checked": ROWS}})
                        self.assertEqual((row["functional_replay"], row["first"], row["mismatches"]),
                                         ("passed", None, 0))
                        self.assertEqual((row["pins"]["status"], row["timing"], row["binding"]),
                                         ("not_run", "not_run", "unchecked"))
        self.assertEqual(report["faults"], dict(signed_first=dict(event=26, port="result",
                         expected="0001111011100001", actual="1111111111100001"),
                         signed_mismatches=146732, zero="rejected_before_simulation"))
