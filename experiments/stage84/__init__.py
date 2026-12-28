"""Inspect a local RC2 installation. No publishing operations."""
from pathlib import Path

from ..stage72 import digest, encode, require, verify
from ..stage83 import KIT, REV, ROOT, builds, read
from ..stage84bom import check_tree
from ..stage84bom.review import review

HERE = Path(__file__).resolve().parent
RECEIPTS = ROOT/"stage83build/rc2"
INVENTORY = ROOT/"stage84bom/rc2.json"
ARCHIVE = "xdl-linux-x86_64.tar.gz"


def inspect(dist):
    """Check against the separately pinned digest before extraction."""
    receipt = builds(RECEIPTS)
    meta = receipt["builds"][0]["package"]
    require(meta["commit"] == REV and meta["sha256"] == KIT, "wrong revision")
    blob = (dist/ARCHIVE).read_bytes()
    require(digest(blob) == KIT, "different archive")
    files = verify(blob, KIT)
    check_tree(dist/"kit", files)
    require(read(dist/"report.json") == meta and digest((dist/"trial.tar.gz").read_bytes()) == meta["trial"]
            and (dist/"SHA256SUMS").read_text() == f"{KIT}  {ARCHIVE}\n", "different checksums")
    require((dist/"isolation.json").read_bytes() == (RECEIPTS/"isolation.json").read_bytes(),
            "changed isolated run")
    inventory = read(INVENTORY)
    review(inventory, RECEIPTS)
    require(inventory["delivery"]["files"] == {k: digest(v) for k, v in files.items()},
            "different inventory")
    return dict(package=meta, inventory=digest(INVENTORY.read_bytes()),
                files=digest(encode(inventory["delivery"]["files"])), scope="local-rc-only")
