import io
import tarfile
import unittest

from .__main__ import archive


class TrialArchive(unittest.TestCase):
    def test_stable_order_and_modes(self):
        files = {"xdl": b"exe", "examples/t.xdl": b"source"}
        data = archive(files)
        self.assertEqual(data, archive(dict(reversed(files.items()))))
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            self.assertEqual(tar.getnames(), sorted(files))
            for member in tar:
                self.assertEqual(member.mtime, 0)
                self.assertEqual(member.mode, 0o755 if member.name == "xdl" else 0o644)
                self.assertEqual(tar.extractfile(member).read(), files[member.name])
