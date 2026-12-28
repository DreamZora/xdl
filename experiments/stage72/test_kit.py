from io import BytesIO
import json
import tarfile
import unittest
from . import TARGET, archive, digest, encode, verify


def example():
    files = {"xdl": b"fake"}
    meta = dict(version="0.6.0", target=TARGET, commit="ab" * 32)
    files["manifest.json"] = encode(dict(**meta, sha256={"xdl": digest(files["xdl"])}))
    trial = digest(archive(files))
    for path in ("examples/stage54bind/local/package.toml", "examples/stage63/budgets.xdlt",
                 "dependencies.json", "START.md", "SUPPORT.md"):
        files[path] = b"content"
    files["release.json"] = encode(dict(**meta, schema=1, channel="engineering-preview",
                                        trial_sha256=trial,
                                        sha256={k: digest(v) for k, v in files.items()}))
    return files


class Kit(unittest.TestCase):
    def test_exact(self):
        raw = archive(example())
        self.assertEqual(verify(raw, digest(raw)), example())
        with self.assertRaisesRegex(ValueError, "external"):
            verify(raw, "00" * 32)

    def test_modified(self):
        files = example()
        for name in files:
            with self.subTest(name=name):
                bad = files.copy()
                del bad[name]
                raw = archive(bad)
                with self.assertRaises(ValueError):
                    verify(raw, digest(raw))
        for edit in ({"unknown": b""}, {"xdl": b"changed"}, {"START.md": b"changed"}):
            raw = archive({**files, **edit})
            with self.assertRaisesRegex(ValueError, "content"):
                verify(raw, digest(raw))

    def test_trial_identity(self):
        files = example()
        for edit in ({"channel": "other"}, {"trial_sha256": "0"}, {"commit": "other"}):
            raw = archive({**files, "release.json": encode({**json.loads(files["release.json"]), **edit})})
            with self.assertRaises(ValueError):
                verify(raw, digest(raw))

    def test_unsafe(self):
        for name, kind, mode in [("../x", tarfile.REGTYPE, 0o644), ("/etc/x", tarfile.REGTYPE, 0o644),
                                 ("xdl", tarfile.SYMTYPE, 0o755), ("xdl", tarfile.REGTYPE, 0o644),
                                 ("xdl", tarfile.REGTYPE, 0o755)]:
            stream = BytesIO()
            with tarfile.open(fileobj=stream, mode="w:gz") as t:
                for _ in range(2 if mode == 0o755 and kind == tarfile.REGTYPE else 1):
                    info = tarfile.TarInfo(name)
                    info.type = kind
                    info.mode = mode
                    t.addfile(info)
            raw = stream.getvalue()
            with self.assertRaisesRegex(ValueError, name):
                verify(raw, digest(raw))
