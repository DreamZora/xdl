"""Audit the archived fault positions and replay the same traffic on today's example."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import unittest

from . import DESIGN, FAULTS, GRAPH, TARGETS
from .oracle import rows, audit

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples/noc"
COMPILER = Path(os.environ.get("XUMI", ROOT / "target/release/xumi"))


def vectors(trace, width):
    def pins(group):
        if width == 8:
            return group
        # Preserve the route, mirror the low tag bit above bit 63 and leave idle words zero.
        result = group.copy()
        names = ("a", "b", "c") if "offers" in group else ("item0", "item1", "item2")
        for key in names:
            word = group[key]
            result[key] = ((word >> 8) << width) | ((word & 1) << (width - 1)) | (word & 255)
        return result

    for sample in trace:
        row = dict(inputs=pins(sample["inputs"]), expect=pins(sample["after"]))
        if sample["before"] is not None:
            row["before"] = pins(sample["before"])
        yield row


class RouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.trace = rows()
        cls.results = json.loads(Path(__file__).with_name("results.json").read_bytes())

    def test_contention_and_three_simultaneous_outputs(self):
        after = [r["after"] for r in self.trace[:7]]
        self.assertEqual(self.trace[1]["before"]["taken"], 5)
        self.assertEqual(after[1]["taken"], 2)
        self.assertEqual([x["present"] for x in after], [0, 0, 0, 4, 7, 1, 0])
        self.assertEqual([after[4]["item"+str(i)] for i in range(3)], [0x122, 0x411, 0xa33])
        self.assertEqual(after[5]["item0"], 0x044)

    def test_current_examples(self):
        for width, name in ((8, "short"), (65, "wide")):
            actual = (EXAMPLE / (name + ".jsonl")).read_text().splitlines()
            self.assertEqual(list(map(json.loads, actual)), list(vectors(self.trace[:7], width)))

    @unittest.skipUnless(COMPILER.is_file(), "build release or set XUMI")
    def test_current_routes(self):
        engines = {"interpreter": COMPILER}
        if "XUMI_ORC" in os.environ:
            engines["orc"] = Path(os.environ["XUMI_ORC"])
        for engine, exe in engines.items():
            for width in (8, 65):
                with self.subTest(engine=engine, width=width):
                    samples = list(vectors(self.trace, width))
                    cmd = [exe, EXAMPLE / "Fabric.xum", "--lib", EXAMPLE / "Merge.xum",
                           "--library-root", ROOT / "stdlib", "-P", f"W={width}",
                           "--sim", "-", "--engine", engine]
                    text = "".join(json.dumps(r) + "\n" for r in samples)
                    lines = subprocess.check_output(cmd, text=True, input=text).splitlines()
                    summary = dict(status="ok", engine=engine, checked=296, samples=296)
                    self.assertEqual(json.loads(lines.pop()), summary)
                    self.assertEqual(len(lines), len(samples))
                    if width == 8:
                        pins = [dict(inputs=row["inputs"], **json.loads(line))
                                for row, line in zip(samples, lines, strict=True)]
                        self.assertEqual(audit(pins), self.results["coverage"])

    def test_ledger_and_full_reset(self):
        seen = audit(self.trace)
        self.assertEqual(seen, self.results["coverage"])
        self.assertEqual(seen, self.results["cases"]["base"]["observed"])
        self.assertEqual(seen["canceled"], 6)
        self.assertEqual(sum(seen["routes"].values()), 223)
        self.assertEqual(len(seen["routes"]), 9)
        self.assertEqual(self.results["trace"], sha256(json.dumps(self.trace, sort_keys=True).encode()).hexdigest())

    def test_reject_stall_route_and_loss(self):
        for index, pin, replacement, message in (
            (5, "item2", 0, "stalled exit"),
            (5, "item0", 0x411, "wrong or repeated delivery"),
            (-2, "present", 0, "missing drain"),
        ):
            trace = deepcopy(self.trace)
            trace[index]["before"][pin] = replacement
            with self.subTest(pin=pin), self.assertRaisesRegex(ValueError, message):
                audit(trace)

    def test_real_edits_and_coverage(self):
        cases = self.results["cases"]
        self.assertEqual(set(cases), {"base", *FAULTS})
        self.assertEqual(set(self.results["rejections"]), {"E_RESET", "E_COMB_LOOP"})
        for key, result in cases.items():
            self.assertEqual(set(result["hardware"]), set(TARGETS))
            sources = {module + ".xdl": (DESIGN/(module + ".xdl")).read_text() for module in GRAPH}
            if key == "base":
                self.assertEqual(result["mapping"]["state_bits"], 80)
                self.assertEqual({h["flops"] for h in result["hardware"].values()}, {80})
            else:
                module, old, new, first = FAULTS[key]
                file = module + ".xdl"
                self.assertEqual(result["first"], list(first))
                self.assertEqual(self.trace[first[0]-1][first[1]][first[2]], first[3])
                self.assertIn(old, sources[file].splitlines()[result["line"]-1])
                self.assertEqual(sources[file].count(old), 1)
                sources[file] = sources[file].replace(old, new)
            self.assertEqual(result["sources"], {k: sha256(v.encode()).hexdigest() for k, v in sources.items()})
