"""The private release cannot be mistaken for a preview or stripped of its terms."""
import json
import unittest

from ..stage72 import archive, digest, encode, verify
from ..stage72.test_kit import example


def kit(channel="stable", omitted=None):
    files = example()
    release = json.loads(files.pop("release.json"))
    meta = json.loads(files["manifest.json"])
    meta["version"] = release["version"] = "1.0.0"
    files["manifest.json"] = encode(meta)
    release["channel"] = channel
    release["trial_sha256"] = digest(archive({k: files[k] for k in ("xdl", "manifest.json")}))
    for doc in ("RIGHTS.md", "LIBRARIES.md", "CHANGES.md"):
        if doc != omitted:
            files[doc] = b"release notes"
    release["sha256"] = {k: digest(v) for k, v in files.items()}
    files["release.json"] = encode(release)
    return archive(files)


class PrivateKit(unittest.TestCase):
    def test_stable_identity(self):
        blob = kit()
        self.assertIn("RIGHTS.md", verify(blob, digest(blob)))
        for channel in ("release-candidate", "engineering-preview"):
            blob = kit(channel)
            with self.assertRaisesRegex(ValueError, "identity"):
                verify(blob, digest(blob))

    def test_resealed_missing_notes(self):
        for doc in ("RIGHTS.md", "LIBRARIES.md", "CHANGES.md"):
            blob = kit(omitted=doc)
            with self.subTest(doc=doc), self.assertRaises(ValueError):
                verify(blob, digest(blob))
