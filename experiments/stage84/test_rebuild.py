from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from . import ARCHIVE, HERE, INVENTORY, KIT, RECEIPTS, REV, builds, digest, encode, inspect, read, review


class Rebuild(TestCase):
    def test_separate_delivery_receipts(self):
        first, second = builds(RECEIPTS)["builds"]
        item = read(HERE/"rebuild.json")
        inventory = read(INVENTORY)
        review(inventory, RECEIPTS)
        self.assertEqual(item, dict(package=first["package"], inventory=digest(INVENTORY.read_bytes()),
                                    files=digest(encode(inventory["delivery"]["files"])),
                                    scope="local-rc-only"))
        self.assertEqual(first, second)
        self.assertEqual((item["package"]["commit"], item["package"]["sha256"]), (REV, KIT))

    def test_untrusted_local_checksum(self):
        with TemporaryDirectory() as tmp:
            dist = Path(tmp)
            changed = b"different archive"
            (dist/ARCHIVE).write_bytes(changed)
            (dist/"SHA256SUMS").write_text(f"{digest(changed)}  {ARCHIVE}\n")
            with self.assertRaisesRegex(ValueError, "different archive"):
                inspect(dist)
