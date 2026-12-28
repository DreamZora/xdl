"""Check the pre-execution gate without relying on an existing binary or network."""
import io
import json
import subprocess
import tarfile
import unittest

from ..stage18.__main__ import archive, digest
from ..stage18.source import cargo, contents
from ..stage51.kit import inventory, verify
from ..stage51.probes import REFERENCE, BLOCK


def sample():
    # Use the real committed documents and sources. The executable here is
    # a byte marker. Nothing in this unit test may attempt to run it.
    config = cargo(REFERENCE)
    features = config["features"]["default"]
    names = inventory(REFERENCE, features)
    tree = subprocess.check_output(["git", "archive", REFERENCE, *sorted(names.keys() - {"README.md"})])
    with tarfile.open(fileobj=io.BytesIO(tree)) as tar:
        files = {m.name: tar.extractfile(m).read() for m in tar if m.isfile()}
    files.update({"README.md": contents(REFERENCE, "experiments/stage18/QUICKSTART.md"),
                  "xdl": b"test-marker"})
    metadata = dict(commit=REFERENCE, channel="local-trial", version=config["package"]["version"],
                    target="x86_64-unknown-linux-gnu", features=features, rustc="rustc test",
                    lock_sha256=digest(contents(REFERENCE, "Cargo.lock")),
                    sha256={k: digest(v) for k, v in files.items()})
    files["manifest.json"] = json.dumps(metadata).encode()
    return files, dict(commit=REFERENCE, compiler=digest(files["xdl"]), sha256=digest(archive(files)))


class ArchiveGate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files, cls.receipt = sample()

    def reject(self, reason, *, files=None, meta=None, receipt=None):
        changed = dict(self.files) if files is None else files
        if meta is not None:
            changed["manifest.json"] = json.dumps(meta).encode()
        with self.assertRaisesRegex(ValueError, reason):
            verify(archive(changed), REFERENCE, self.receipt if receipt is None else receipt)

    def test_valid(self):
        meta, files = verify(archive(self.files), REFERENCE, self.receipt)
        self.assertEqual(files, self.files)
        self.assertEqual(meta["features"][-2:], ["native", "reset-budgets"])

    def test_features(self):
        meta = json.loads(self.files["manifest.json"])
        features = meta["features"]
        for wrong in (features[:3], features[:4], [*features, "llvm-orc"],
                      [*features[:-1], "llvm-orc"], [*features[:-1], "native"], features[::-1]):
            with self.subTest(wrong=wrong):
                self.reject("kit features", meta=dict(meta, features=wrong))

    def test_control_fields(self):
        meta = json.loads(self.files["manifest.json"])
        for field in ("commit", "version", "channel", "target", "lock_sha256"):
            with self.subTest(field=field):
                self.reject(f"kit {field}", meta={**meta, field: "stale"})
        del meta["features"]
        self.reject("manifest keys", meta=meta)
        duplicate = b'{"version":"old",' + self.files["manifest.json"][1:]
        self.reject("duplicate JSON key", files={**self.files, "manifest.json": duplicate})

    def test_members(self):
        files = dict(self.files)
        del files[BLOCK]
        self.reject("missing members", files=files)
        for name in ("more.xdl", "../xdl", "/xdl"):
            self.reject("unexpected or duplicate", files={**self.files, name: b"extra"})
        meta = json.loads(self.files["manifest.json"])
        del meta["sha256"][BLOCK]
        self.reject("manifest inventory", meta=meta)

    def test_wrong_content(self):
        files = {**self.files, BLOCK: b"changed"}
        self.reject("wrong checksum", files=files)
        meta = json.loads(self.files["manifest.json"])
        meta["sha256"][BLOCK] = digest(files[BLOCK])
        self.reject("wrong source", files=files, meta=meta)
        files = {**self.files, "xdl": b"wrong build"}
        meta = json.loads(self.files["manifest.json"])
        meta["sha256"]["xdl"] = digest(files["xdl"])
        self.reject("receipt executable", files=files, meta=meta)

    def test_wrong_receipt(self):
        self.reject("receipt commit", receipt=dict(self.receipt, commit="HEAD"))
        self.reject("receipt archive", receipt=dict(self.receipt, sha256="old package"))
