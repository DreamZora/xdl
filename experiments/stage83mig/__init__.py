"""RC2 comparisons against installed preview and RC1, including the F47 source change."""
from pathlib import Path
import subprocess

from xdl_tools.coverage import require
from xdl_tools.project import digest
from ..stage76 import fingerprint, inventory
from ..stage76.__main__ import identify
from ..stage77.__main__ import package
from ..stage83build import MASK, VERSION as RC2, read, verify_evidence

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
MEMBER = "std.bits.XMaskMerge"


def history():
    return read(HERE.parent / "stage76/results.json")


def old_and_new():
    return (digest(HERE.parent / "stage78mask/before/XMaskMerge.xdl"), digest(ROOT / MASK))


def library_delta(old, new):
    """Check all shipped files, not just the ones used by the example."""
    first, second = old_and_new()
    key = MASK.removeprefix("stdlib/")
    require(first != second and old[key] == first and new == (old | {key: second}),
            "unexpected standard-library changes")
    require(all(digest(ROOT / "stdlib" / k) == v for k, v in new.items()),
            "working sources differ from the installed library")
    return dict(files=len(new), before=first, after=second)


def identify_all(preview, rc1, compiler, orc, revision):
    previous = history()["kits"]
    kits = dict(preview=identify(preview, "0.6.0", False), rc1=identify(rc1, "1.0.0-rc.1", False),
                rc2=identify(compiler, RC2, False))
    require(kits["preview"] == previous["old"] and kits["rc1"] == previous["new"], "wrong baseline kit")
    kit = kits["rc2"]
    dist = compiler.parent.parent
    built = package(dist.parent)
    f45 = read(dist.parent / "f45.json")
    verify_evidence(revision, built, read(compiler.parent / "release.json"), f45, read(dist / "isolation.json"))
    require(f45["binaries"]["orc"] == digest(orc)
            and subprocess.check_output([orc, "--version"], text=True).strip() == kit["version"],
            "inconsistent source, package or executable")
    require(inventory(rc1.parent / "examples") == inventory(compiler.parent / "examples"),
            "unreviewed example change")
    delta = library_delta(inventory(rc1.parent / "stdlib"), inventory(compiler.parent / "stdlib"))
    info = digest(compiler.parent / "LIBRARIES.md")
    require(info == digest(HERE.parent / "stage83build/LIBRARIES.md"), "wrong compatibility guide")
    return dict(kits=kits, orc=digest(orc), package=built["sha256"], mask=delta, libraries=info,
                examples=fingerprint(inventory(compiler.parent / "examples")))
