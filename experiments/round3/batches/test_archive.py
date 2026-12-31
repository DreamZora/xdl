"""Check the retained findings without a compiler or EDA installation."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ...round1.monitor.properties import Difference
from ...round2.monitor.progress import Progress
from ...stage7d.measure import digest
from . import adapt, events, oracle


def report(name):
    return json.loads(Path(__file__).with_name(name).read_text())


class MonitorTests(unittest.TestCase):
    def test_first_contact(self):
        rows, prefix = adapt.suite()
        actual = [(rows[0][0], rows[0][1], None), *rows[1:]]
        self.assertEqual(oracle.audit(actual), prefix)
        with self.assertRaises(Difference) as caught:
            events.check.named(events.STICKY, events.decode(actual), events.decode(rows))
        self.assertEqual(caught.exception.key, (9, "after", "done", 1, 0))
        result = report("results.json")["monitor"]
        self.assertEqual(events.check.named(events.PULSE, events.decode(actual), events.decode(rows)),
                         result["pulse"])
        self.assertEqual(result["prefix"], prefix)
        late = {}
        for name, (_, _, _, key) in oracle.FAULTS.items():
            fault = result["faults"][name]
            self.assertEqual(fault["pins"]["key"], list(key))
            pulse = fault["pulse"] and fault["pulse"]["key"]
            if pulse != list(key):
                late[name] = pulse
        self.assertEqual(late, {"permit": [2, "after", "part_ready", 0, 1],
                                "ghost": [2, "before", "done", 0, 1], "leak": None})

    def test_progress_distinctions(self):
        score = Progress(2)
        with self.assertRaisesRegex(ValueError, "untriggered"):
            score.report()
        score.step(1, 2, 0, False)
        score.step(2, 0, 0, False)
        with self.assertRaisesRegex(ValueError, "premise_absent"):
            score.report()
        score.step(3, 0, 0, True)
        with self.assertRaises(Difference) as caught:
            score.step(4, 0, 1, True)
        self.assertEqual(caught.exception.key, (4, "after", "pending", 0, 1))
        self.assertEqual(score.last, "timeout")
        score = Progress(2)
        score.step(1, 2, 0, False)
        score.step(2, 0, 1, True)
        score.step(3, 0, 1, True)
        self.assertEqual(score.report()["peak_wait"], 2)


class ArchiveTests(unittest.TestCase):
    def test_sources_and_hardware(self):
        archive = report("results.json")
        self.assertFalse(archive["quick"])
        self.assertEqual(set(archive["binaries"]), {"orc", "interpreter"})
        self.assertEqual(set(archive["versions"]), set(adapt.MODES))
        targets = {"sv", "v", "rtlil", "gates"}
        for mode, result in archive["versions"].items():
            with self.subTest(mode=mode), TemporaryDirectory() as src:
                spec = adapt.version(Path(src), mode)
                # The sealed source inventory predates the .xum extension.
                files = {p.with_suffix(".xdl").name: digest(p) for p in spec.SOURCES}
                self.assertEqual(result["source"]["sha256"], files)
                self.assertEqual(result["mapping"]["sources"], files)
                self.assertEqual(result["mapping"]["state_bits"], 54)
                self.assertEqual({k: v["target"] for k, v in result["calls"].items()},
                                 spec.GRAPH["Batch"])
                self.assertEqual(set(result["hardware"]), targets)
                for stats in result["hardware"].values():
                    self.assertEqual((stats["flops"], stats["logic_depth"], stats["ready_depth"]),
                                     (54, 9, 6))
                self.assertEqual(set(result["faults"]), set(oracle.FAULTS))
                for key, fault in result["faults"].items():
                    self.assertEqual(fault["first_difference"], list(spec.FAULTS[key][-1]))
                    self.assertEqual(set(fault["hardware"]), targets)
                    self.assertEqual(len(fault["diagnostic"]), 2)

    def test_cost_pairs_and_output_identity(self):
        archive = report("results.json")
        costs = report("cost.json")
        self.assertEqual(costs["compiler"], archive["binaries"]["interpreter"])
        self.assertEqual(set(costs["versions"]), set(adapt.MODES))
        for items in costs["postprocess_ns"].values():
            self.assertEqual(len(items), 101)
        for name, item in costs["versions"].items():
            run = archive["versions"][name]
            self.assertEqual(item["sources"], run["mapping"]["sources"])
            self.assertEqual(item["vectors_sha256"], run["vectors_sha256"])
            self.assertEqual(item["fault"]["line"], run["faults"]["permit"]["line"])
            loc = item["schedule"]["fault"]["diagnostic"]["primary"]
            self.assertEqual([loc["line"], loc["column"]], run["faults"]["permit"]["diagnostic"])
            self.assertEqual(set(item["times_ns"]), {"check", "replay", "fault", "repair"})
            for pair in item["times_ns"].values():
                self.assertEqual(set(pair), {"cold", "warm"})
                self.assertTrue(all(len(ns) == 101 and min(ns) > 0 for ns in pair.values()))
            self.assertEqual(set(item["cold"]), set(run["hardware"]) | {"sim"})
            for target, stats in item["cold"].items():
                if target != "sim":
                    self.assertEqual(stats["sha256"], run["hardware"][target]["sha256"])
                for field in ("ns", "peak_kib"):
                    self.assertEqual(len(stats[field]), 11)
                    self.assertGreater(min(stats[field]), 0)
