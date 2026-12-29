"""Reject unlisted components even when someone regenerates the inner checksums."""
from unittest import TestCase
from unittest.mock import patch
import json

from . import (LIBRARIES, SOURCES, archive, compose, digest, encode,
               read_members, verify)
from .isolate import arithmetic, slot


class Delivery(TestCase):
    def setUp(self):
        self.rev = "1" * 64
        self.sources = {p: p.encode() for p in SOURCES}
        self.lock = b'[[package]]\nname="lib"\nversion="1"\nsource="source"\nchecksum="sum"\n'
        self.deps = {"lib@1": dict(checksum="sum", source="source", license="MIT")}
        self.blob = compose(self.rev, self.sources, self.lock, b"\x7fELFsample", self.deps, "rustc test")
        self.enterContext(patch(__package__ + ".inputs", return_value=(self.sources, self.lock)))
        self.enterContext(patch(__package__ + ".TARGET_DEPS", digest(encode(self.deps))))

    def test_external_identity(self):
        files = verify(self.blob, digest(self.blob), self.rev)
        self.assertEqual({k for k in files if k.startswith("stdlib/")}, LIBRARIES)
        self.assertEqual(len(LIBRARIES), 5)
        self.assertNotIn("manifest.json", files)
        with self.assertRaisesRegex(ValueError, "external"):
            verify(self.blob, "0" * 64, self.rev)
        with self.assertRaisesRegex(ValueError, "identity"):
            verify(self.blob, digest(self.blob), "2" * 64)

    def test_extra_source_and_missing_file(self):
        for name in ("stdlib/trial.xdl", "experiments/stdlib/XMux.xdl", "stdlib/std/XCutReady.xdl",
                     "examples/std/StoredFifo.xdl", "manifest.json", "RIGHTS.md", "stdlib/std/flow.xdl"):
            with self.subTest(name):
                files = read_members(self.blob)
                release = json.loads(files.pop("release.json"))
                if name in files:
                    del files[name]
                else:
                    files[name] = b"other"
                release["sha256"] = {k: digest(v) for k, v in files.items()}
                blob = archive({**files, "release.json": encode(release)})
                with self.assertRaisesRegex(ValueError, "archive membership"):
                    verify(blob, digest(blob), self.rev)

    def test_alias_or_modified_example(self):
        for path in ("stdlib/std/numeric.xdl", "examples/std/LimitStage.xdl"):
            changed = {**self.sources, path: b"import std.storage"}
            blob = compose(self.rev, changed, self.lock, b"\x7fELFsample", self.deps, "rustc test")
            with self.assertRaisesRegex(ValueError, "pinned inputs"):
                verify(blob, digest(blob), self.rev)

    def test_missing_inventory(self):
        blob = compose(self.rev, self.sources, self.lock, b"\x7fELFsample", {}, "rustc test")
        with self.assertRaisesRegex(ValueError, "target inventory"):
            verify(blob, digest(blob), self.rev)

    def test_independent_vectors(self):
        rows = list(arithmetic("XNarrow", 9))
        self.assertEqual(rows[128]["expect"], dict(low_bits=128, saturated=127, clipped=1))
        self.assertEqual(rows[-129]["expect"], dict(low_bits=127, saturated=128, clipped=1))
        self.assertEqual(rows[-128]["expect"], dict(low_bits=128, saturated=128, clipped=0))
        self.assertEqual(list(arithmetic("XExtend", 8))[-1]["expect"], dict(zero_ext=255, sign_ext=2047))
        words = list(slot(16))
        self.assertEqual(words[2]["expect"], dict(ready_in=0, valid_out=1, data_out=65535))
        self.assertEqual(words[3]["expect"], dict(ready_in=1, valid_out=1, data_out=0))
        self.assertEqual(words[5]["expect"], dict(ready_in=1, valid_out=0, data_out=65535))
