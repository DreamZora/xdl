"""Offline checks for assembly, cycle accuracy, corruption detection and archived totals."""
from hashlib import sha256
from itertools import islice
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..n4a import layout
from ..stage5.runner import edit
from ..stage7d.measure import digest
from . import audit, board, faults, firmware, generate, system

REPORT = json.loads(Path(__file__).with_name("results.json").read_bytes())
PROJECTS = REPORT["projects"]


class SystemTest(unittest.TestCase):
    def test_materialized_images_and_graph(self):
        self.assertEqual(REPORT["top"], generate.TOP)
        self.assertEqual((REPORT["outputs"], REPORT["bits"]), (len(generate.OUTPUTS),
                                                                sum(generate.OUTPUTS.values())))
        self.assertEqual(set(PROJECTS), set(firmware.PROFILES))
        for profile, result in PROJECTS.items():
            with self.subTest(profile=profile), TemporaryDirectory() as tmp:
                work = Path(tmp)
                _, graph, _ = generate.materialize(work, profile)
                self.assertEqual(len(graph), 32)
                self.assertEqual(set(graph), {generate.TOP} |
                                 {child for group in graph.values() for child in group.values()})
                self.assertEqual(digest(work/"project.json"), result["manifest_sha256"])
                self.assertEqual(sha256(firmware.image(profile)).hexdigest(), result["firmware_sha256"])
                self.assertEqual(sha256(layout.expected()).hexdigest(), result["memory"]["memory_sha256"])
                with self.assertRaisesRegex(ValueError, "empty project"):
                    generate.materialize(work, profile)
                self.assertEqual(digest(work/"project.json"), result["manifest_sha256"])

    def test_all_profiles(self):
        for profile, result in PROJECTS.items():
            retry = profile.endswith("_retry")
            count = 2+retry
            cpu, memory = result["cpu"], result["memory"]
            self.assertEqual(cpu["irq_count"], count if profile.startswith("irq") else 0)
            self.assertEqual(cpu["mret_count"], cpu["irq_count"])
            self.assertEqual(cpu["services"], [4]*retry+[2, 2])
            self.assertEqual(result["uart"], [49, 50])
            self.assertEqual(memory["protocol"]["handshakes"],
                             dict(ar=21*count, r=82*count, aw=110+retry, b=110+retry, w=438+4*retry))
            self.assertEqual(memory["protocol"]["responses"]["b"]["10"], retry)
            self.assertGreater(memory["collisions"], 0)
            self.assertEqual(memory["cpu"]["wins"]+memory["dma"]["wins"], memory["collisions"])
            self.assertEqual([c["writes"] for c in memory["commands"]], [4]*retry+[219, 219])
            self.assertEqual(result["phases"], 2*(result["samples"]+1024)-1)
            self.assertEqual(result["scan"], 1024)
            self.assertEqual(len(result["observation_faults"]), 8)
            self.assertIn("E_TARGET: LLVM ORC does not support memory cells", result["orc"])
        self.assertEqual(sum(p["phases"] for p in PROJECTS.values()), 74654)
        self.assertGreater(PROJECTS["poll"]["memory"]["dma"]["wins"], 0)

    def test_same_jobs_as_cpu_copy(self):
        original = json.loads((Path(__file__).parents[1]/"n4a/results.json").read_bytes())
        self.assertEqual(original["layout"]["initial_sha256"], sha256(layout.initial()).hexdigest())
        self.assertEqual(original["layout"]["jobs"], [case.name for case in layout.JOBS])
        for record in PROJECTS.values():
            self.assertEqual(record["scan"], original["scan"])
            self.assertEqual(record["memory"]["memory_sha256"], original["layout"]["final_sha256"])
            self.assertEqual(record["uart"], original["cpu"]["uart"])
            completed = [cmd for cmd in record["memory"]["commands"] if not cmd["error"]]
            for dma, cpu in zip(completed, original["jobs"], strict=True):
                self.assertEqual(dma["last_store"]-dma["clear"], cpu["last_store"]-cpu["start"])

    def test_reference_retry(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            case = system.prepare(work, "poll_retry", compiler=None)
            archived = PROJECTS[case.profile]
            self.assertEqual(digest(work/"vectors.jsonl"), archived["vectors_sha256"])
            actual = audit.audit(case)
            for key in ("samples", "scan", "uart", "lite", "cpu", "memory"):
                self.assertEqual(actual[key], archived[key])
            scan = case.rows[case.samples:]
            with self.assertRaisesRegex(ValueError, "incomplete"):
                audit.scan(scan[:-1], case.profile)
            scan[512][2]["probe_ram"] = scan[0][2]["probe_ram"]
            with self.assertRaisesRegex(ValueError, "word 512.*probe_ram"):
                audit.scan(scan, case.profile)

    def test_bad_prefixes(self):
        rows = list(islice(board.trace("irq"), 3))
        with self.assertRaisesRegex(ValueError, "sample 4: length mismatch"):
            system.compare(rows, "irq")
        rows[1][2]["m0_arvalid"] ^= 1
        with self.assertRaisesRegex(ValueError, "sample 2 before m0_arvalid"):
            system.compare(rows, "irq")
        rows[0][1]["tx"] = True
        with self.assertRaisesRegex(ValueError, "sample 1 after tx"):
            system.compare(rows, "irq")
        del rows[0][1]["tx"]
        with self.assertRaisesRegex(ValueError, "sample 1 after: unexpected pin set"):
            system.compare(rows, "irq")

    def test_negative_sites(self):
        observed = PROJECTS["poll_retry"]["source_faults"]
        self.assertEqual(set(observed), set(faults.FAULTS))
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            generate.materialize(work, "poll_retry")
            for name, (unit, old, new, n, side, key, want, got) in faults.FAULTS.items():
                text = (work/(unit+".xdl")).read_text()
                record = observed[name]
                self.assertEqual(sha256(edit(text, old, new).encode()).hexdigest(), record["sha256"])
                self.assertEqual(record["line"], text[:text.index(old)].count("\n")+1)
                marker = f"E_MISMATCH: sample {n} phase={side} signal={key} expected={want} actual={got}"
                self.assertIn(marker, record["diagnostic"])
