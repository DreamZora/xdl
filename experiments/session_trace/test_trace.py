"""Check the comparison independently of /usr/bin/time and the live compiler."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .__main__ import compare, write_stimulus


class Framing(unittest.TestCase):
    def test_compare(self):
        old = b'{"artifacts":{},"ok":true,"trace":[{},1]}\n'
        new = b'{"trace":[{},1],"artifacts":{},"ok":true}\n'
        self.assertEqual(compare(old, new), b'[{},1]')
        for changed in (new[:-1], new + new, new.replace(b'1', b'2'),
                        new.replace(b'true', b'false'), new.replace(b'{},1', b'1,{}')):
            with self.assertRaises(ValueError):
                compare(old, changed)
        with self.assertRaises(ValueError):
            compare(old + old, new)

    def test_archives(self):
        with TemporaryDirectory() as work:
            stim = Path(work) / "rows"
            write_stimulus(stim, 131072)
            data = stim.read_bytes()
        for engine in ("interpreter", "orc"):
            archive = Path(__file__).with_name(engine + ".json")
            report = json.loads(archive.read_text())
            self.assertEqual(report["samples"], data.count(b'\n'))
            self.assertEqual(report["input_bytes"], len(data))
            self.assertEqual(report["input_sha256"], sha256(data).hexdigest())
            self.assertEqual(report["engine"], engine)
            self.assertEqual(len(report["pairs"]), 7)
            for pair in report["pairs"]:
                self.assertEqual(set(pair), {"buffered", "stream"})
                for stats in pair.values():
                    self.assertGreater(stats["rss_kib"], 0)
                    self.assertGreater(stats["wall_ns"], 0)
