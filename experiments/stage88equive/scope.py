"""Check source boundaries on the two reconstructed static builds."""
from hashlib import sha256

from ..stage74.report import require
from ..stage88verify import SOURCES
from ..stage88verify.build import source

CHANGED = {"lib.rs", "main.rs", "rtl/mapping.rs", "rtlil.rs", "verify_map.rs"}


def comparable(files):
    # Compare everything outside the strict decoder, the verifier entry and
    # the old-row branch. In particular keep the writer's None => row arm.
    files = files.copy()
    del files["verify_map.rs"]
    files["lib.rs"] = (files["lib.rs"].replace("mod verify_map;\n", "")
                      .replace("pub use verify_map::SavedMap;\n", ""))
    main = files["main.rs"].replace("mod verify_map;\n", "").replace("use xdl::SavedMap;\n", "")
    files["main.rs"] = main[:main.index("    fn verify(")] + main[main.index("    fn replay("):]
    files["rtl/mapping.rs"] = files["rtl/mapping.rs"].replace(
        "pub(crate) fn verify_owned_netmap", "pub fn verify_owned_netmap")
    rtlil = files["rtlil.rs"]
    pos = rtlil.index("    let value = match previous {\n        None => row,")
    begin = rtlil.index("        Some(old) =>", pos)
    files["rtlil.rs"] = rtlil[:begin] + rtlil[rtlil.index("    };\n    def.get_mut", begin):]
    return files


def boundary(build):
    require({role: source(build / role) for role in "AB"} == SOURCES, "wrong compiler sources")
    roots = [build / role / "src" for role in "AB"]
    a, b = [{str(path.relative_to(root)): path.read_text() for path in root.rglob("*.rs")}
            for root in roots]
    require(a.keys() == b.keys() and {k for k in a if a[k] != b[k]} == CHANGED,
            "unexpected source files")
    same = comparable(a)
    require(comparable(b) == same, "unexpected change outside verification")
    return {k: sha256(same[k].encode()).hexdigest() for k in sorted(CHANGED & same.keys())}
