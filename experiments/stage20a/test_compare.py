"""Offline checks on real inputs, archived hardware and the adapter failure boundary."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..stage17 import SAMPLES, TARGETS
from .bench import ARCHIVE, AUDIO, fixture, migrate
from .syntax import BindingError, PROTOTYPES, cost, lower


def archive(name):
    return json.loads(Path(__file__).with_name(name + ".json").read_bytes())


class Comparison(unittest.TestCase):
    def test_regenerate_sources_and_costs(self):
        p, n = archive("prototypes"), archive("native")
        self.assertEqual(p["compiler"], n["baseline"])
        self.assertEqual(p["compiler"], ARCHIVE["compiler"])
        self.assertEqual(set(p["projects"]), {*SAMPLES, AUDIO})
        self.assertEqual(p["projects"].keys(), n["projects"].keys())
        for top, prototype in p["projects"].items():
            native = n["projects"][top]
            self.assertEqual(prototype["expected"], native["expected"])
            self.assertEqual(prototype["styles"]["file"], native["styles"]["file"])
            with TemporaryDirectory() as tmp:
                _, files, keys, _, _ = fixture(Path(tmp), top)
                for style in ("file", "native", *PROTOTYPES):
                    data = (native if style == "native" else prototype)["styles"][style]
                    new = migrate(files, keys, style)
                    counts = cost(files, new, keys if style != "file" else {})
                    for k, value in counts.items():
                        self.assertEqual(data[k], value, (top, k, style))
                    if style in PROTOTYPES:
                        for path, text in new.items():
                            self.assertEqual(lower(path, text, style, keys, new), files[path])

    def test_hardware_and_faults(self):
        n = archive("native")["projects"]
        for top, old in ARCHIVE["projects"].items():
            new = n[top]
            self.assertEqual(new["expected"]["samples"], SAMPLES[top])
            self.assertEqual(new["expected"]["pins"], old["pins"])
            self.assertEqual(new["first"], {k: f["first"] for k, f in old["faults"].items()})
            for t in TARGETS:
                hw = new["synthesis"][t]
                self.assertEqual(old["hardware"][t]["sha256"], new["expected"]["hardware"][t])
                self.assertEqual(new["raw"][t], hw["sha256"])
                self.assertNotEqual(new["raw"][t], new["expected"]["hardware"][t])
                for k in ("cells", "flops"):
                    self.assertEqual(hw[k], old["hardware"][t][k])

    def test_resolution_reads_candidate_text(self):
        with TemporaryDirectory() as tmp:
            entry, files, keys, _, _ = fixture(Path(tmp), AUDIO)
            for style in PROTOTYPES:
                new = migrate(files, keys, style)
                typo = new[entry].replace("board", "typo", 1)
                with self.assertRaisesRegex(BindingError, "unknown key typo.Samples"):
                    lower(entry, typo, style, keys, new)
                if style != "direct":
                    missing = "\n".join(new[entry].splitlines()[1:])
                    with self.assertRaisesRegex(BindingError, "missing import Samples"):
                        lower(entry, missing, style, keys, new)

    def test_move_and_private_member(self):
        prototypes = archive("prototypes")["projects"][AUDIO]["styles"]
        native = archive("native")["projects"][AUDIO]["styles"]["native"]
        for style, item in {**prototypes, "native": native}.items():
            self.assertEqual(item["repairs"], 2 if style == "file" else 1)
            diagnostics = item["diagnostics"]
            self.assertEqual(diagnostics["private"][0], "E_VISIBILITY")
            self.assertEqual(diagnostics["stale"][0], "E_IO")
            self.assertEqual(diagnostics["up_stale"], diagnostics["stale"])
            self.assertEqual("internal" in diagnostics, style == "file")
            self.assertEqual("up_internal" in diagnostics, style == "file")
            self.assertEqual("duplicate" in diagnostics, style != "direct")
        self.assertEqual(native["diagnostics"]["missing"][0], "E_IMPORT")
        self.assertEqual(native["diagnostics"]["checkout_stale"][0], "E_IO")
