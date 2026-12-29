"""Keep archive checks independent from the host EDA installation."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .archive import HERE, normalized, read, video
from .stream import vectors


class StreamChecks(unittest.TestCase):
    def test_stream_delivers_every_pixel_through_stalls(self):
        with TemporaryDirectory() as tmp:
            result = vectors(Path(tmp)/"inputs.jsonl", frames=8)
        self.assertEqual((result["frames"], result["accepted"], result["outputs"]), (8, 280, 120))
        self.assertGreater(result["blocked"], 0)
        self.assertGreater(result["tail_stalls"], 0)
        self.assertLess(result["fault"]["index"], result["samples"])
        self.assertEqual(result["fault"]["phase"], "before")

    def test_late_first_error_and_repair_are_required(self):
        data = dict(video=read(HERE.parent/"video/results.json"), raster=read(HERE/"stream-reference.json"))
        tool = data["raster"]["compiler"]
        data["video"]["compiler"] = tool
        video(data, tool)
        for target, key, value in (("traces", "repair", "wrong"), ("traces", "prefix", "short"),
                                   ("fault", "index", 107385), ("fault", "phase", "after")):
            changed = deepcopy(data)
            changed["raster"][target][key] = value
            with self.assertRaisesRegex(ValueError, "raster"):
                video(changed, tool)
        del data["video"]["stall"]
        with self.assertRaisesRegex(ValueError, "video"):
            video(data, tool)

    def test_command_must_point_to_the_selected_installation(self):
        folder = Path("/temporary/project")
        exe = folder/"release/kit/xdl"
        correct = ["--compiler", str(exe), "--json", str(folder/"irq.json")]
        self.assertEqual(normalized(correct.copy(), "irq", exe, folder),
                         ["--compiler", "kit/xdl", "--json", "irq.json"])
        for cmd in (correct + correct[:2], ["--compiler", "a-copy", *correct[2:]], correct[:2], correct[:-1]):
            with self.assertRaisesRegex(ValueError, "path"):
                normalized(cmd, "irq", exe, folder)
