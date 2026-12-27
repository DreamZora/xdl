from hashlib import sha256
import json
from pathlib import Path
import unittest

from ..stage5.runner import edit
from ..stage8b.hardware.runner import TARGETS
from ..stage8b.storage.rtl import bits
from ..syntax.verify_rtl import ROOT
from . import PORTS, SOURCES, W, H
from .__main__ import FAULTS
from .oracle import Stream, convolve, coverage, suite


class VideoTest(unittest.TestCase):
    def test_kernel(self):
        image = [0]*(W*H)
        image[0] = 1  # Both gradients are -1, exactly half a unit after scaling.
        self.assertEqual(convolve(image, 0, 0)["strength"], 1)
        image[0] = 0
        for i in (W+2, 2*W, 2*W+1, 2*W+2):
            image[i] = 255
        self.assertEqual(convolve(image, 0, 0)["strength"], 255)
        self.assertEqual(convolve([255-v for v in image], 0, 0)["strength"], 255)

    def test_two_slots_and_reset(self):
        flow = Stream()
        flow.edge(rst=1)
        for pixel in range(18):
            flow.edge(pixel)
        flow.edge(99, ready=0)
        pins = flow.rows[-1]["before"]
        self.assertEqual((pins["ready_in"]["value"], pins["strength"]["value"]), (0, 16))
        with self.assertRaisesRegex(ValueError, "stalled"):
            flow.edge(100, ready=0)
        flow.edge(99, ready=0, rst=1)
        self.assertIsNone(flow.result)
        self.assertIsNone(flow.window)
        for _ in range(17):
            flow.edge(255)
        self.assertIsNone(flow.result)
        flow.edge()
        self.assertEqual((flow.result["first"], flow.result["strength"]), (1, 0))

    def test_delivery(self):
        rows, frames = suite()
        stats = coverage(rows, frames)
        self.assertEqual((stats["outputs"], stats["lines"], stats["frames"]), (150, 30, 10))
        self.assertGreater(stats["blocked"], 0)
        self.assertGreater(stats["tail_stalls"], 0)
        # First frame last output and first input of frame 2 can overlap.
        self.assertEqual(rows[36]["inputs"]["pixel"], 255)
        self.assertEqual(rows[36]["after"]["last_out"]["value"], 1)
        rows[37]["before"]["last_out"]["value"] = 0
        with self.assertRaisesRegex(ValueError, "delivery"):
            coverage(rows, frames)

    def test_archive(self):
        report = json.loads(Path(__file__).with_name("results.json").read_bytes())
        rows, frames = suite()
        self.assertEqual(report["samples"], len(rows))
        self.assertEqual(report["coverage"], coverage(rows, frames))
        self.assertEqual(report["corpus_sha256"], sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest())
        for key in ("baseline", *FAULTS):
            sources = {Path(p).name: (ROOT/p).read_text() for p in SOURCES}
            result = report[key]
            if key in FAULTS:
                file, old, new, diff = FAULTS[key]
                n, side, pin, want, got = diff
                self.assertEqual(result["first_difference"], list(diff))
                self.assertEqual(bits(rows[n-1][side][pin], PORTS[1][pin]), want)
                self.assertNotEqual(want, got)
                self.assertEqual(result["line"], sources[file][:sources[file].index(old)].count("\n")+1)
                sources[file] = edit(sources[file], old, new)
            self.assertEqual(result["sources"], {k: sha256(v.encode()).hexdigest() for k, v in sources.items()})
            self.assertEqual(set(result["hardware"]), set(TARGETS))
            for target in result["hardware"].values():
                self.assertGreater(target["cells"], target["flops"])
                self.assertGreaterEqual(target["flops"], 2*W*8)
