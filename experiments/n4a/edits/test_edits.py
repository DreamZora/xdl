from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ...r5.edits import fingerprint
from ...stage7d.long_session import encode
from .. import project
from . import IMAGES, ORDER, RAM, ROM, expected_trace, fixture, snapshot


class TestEdits(unittest.TestCase):
    def test_only_expected_words_change(self):
        here = Path(__file__).parent
        results = json.loads((here/"results.json").read_text())
        firmware = json.loads((here.parent/"results.json").read_text())
        self.assertEqual(results["program"], {k: firmware[k] for k in results["program"]})
        basic, _, ref, observations = fixture(None, True)
        self.assertEqual(ref, results["baseline"])
        self.assertEqual(observations["basic"], results["projects"]["basic"]["trace_sha256"])
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            project.prepare(work)
            poll = {p.name: p.read_text() for p in work.iterdir() if p.is_file()}
        for label, metrics in results["projects"].items():
            files = snapshot(basic if label == "basic" else poll, label)
            hashes = {k: fingerprint(files[p]) for k, p in IMAGES.items()}
            self.assertEqual(hashes, metrics["images"])
            self.assertEqual(fingerprint(files["project.json"]), metrics["manifest_sha256"])
            if label != "basic":
                self.assertEqual(json.loads(files["project.json"])["images"], hashes)
        self.assertEqual(len({p["trace_sha256"] for p in results["projects"].values()}), 4)

    def test_scan_alias_and_endpoints(self):
        rows = []
        checks = []
        for i in (255, 256, 511, 767, 1023):
            data = dict(probe_ram=0, probe_rom=0)
            rows.append((dict(scan=1, scan_addr=i), data, data))
            observed = dict(probe_ram=RAM if i == 1023 else 0, probe_rom=ROM if i != 256 else 0)
            checks.append(dict(sample=len(rows), before=observed, after=observed))
        checks.append(dict(checked=0, engine="interpreter", samples=len(rows), status="ok"))
        self.assertEqual(expected_trace(rows, "both"), sha256((encode(checks)+"}\n").encode()).hexdigest())

    def test_restoration(self):
        report = json.loads(Path(__file__).with_name("results.json").read_text())
        steps = report["steps"]
        self.assertEqual(tuple(s["label"] for s in steps), ORDER)
        self.assertEqual([len(s["rebuilt"]) for s in steps if "rebuilt" in s], [23, 19, 2, 2, 0, 2, 2, 9])
        for n, module in [(2, "ScratchRam"), (3, "BootRom"), (6, "BootRom"), (7, "ScratchRam")]:
            self.assertEqual(set(steps[n]["rebuilt"]), {"PollSoc", module})
        self.assertEqual(steps[4]["diagnostic"]["code"], "E_IMAGE")
        self.assertEqual(steps[4]["diagnostic"]["primary"]["line"], 1024)
        self.assertEqual(steps[5]["reused"], 33)
