"""Repeat the fixed mixed workload with three distinct executable files."""
from pathlib import Path
import argparse
import os
from tempfile import TemporaryDirectory

from ..f62verify import identities
from ..f62verify.__main__ import check
from ..patch_release import COMPILER, digest, encode, read, require
from ..patch_matrix import HERE as MATRIX
from ..release_perf import BASE, engine_checks, verify_engines
from ..release_perf.__main__ import save
from ..stage87mixed.__main__ import collect


def copies(root, base, release, jit):
    tools = {"llvm": jit}
    for name, src in (("base", base), ("repeat", base), ("fast", release)):
        out = root / name.ljust(6, "0")
        with out.open("xb") as sink:
            sink.write(src.read_bytes())
        out.chmod(0o755)
        tools[name] = out
    paths = [tools[n] for n in ("base", "repeat", "fast")]
    require(len({p.stat().st_ino for p in paths}) == 3 and len({len(bytes(p)) for p in paths}) == 1
            and all(p.stat().st_nlink == 1 for p in paths), "shared executable or uneven paths")
    return tools


def run(out, base, release, jit, control):
    out.mkdir()
    ids = identities(COMPILER, read(MATRIX / "results.json")["hashes"]["jit"])
    with TemporaryDirectory() as tmp:
        tools = copies(Path(tmp), base, base if control else release, jit)
        if control:
            ids["fast"] = BASE
        else:
            check(tools, ids)
            engines = engine_checks(tools)
            require(verify_engines(engines) == 229, "engine controls")
            save(out / "controls.json.gz", dict(programs=ids, engines=engines))
        require(os.getloadavg()[0] < 12, "load")
        collect(tools, out / "mixed.json.gz", expected_tools=ids)
        files = {p.name: digest(p.read_bytes()) for p in out.glob("*.json.gz")}
        (out / "manifest.json").write_bytes(encode(dict(
            version="same" if control else "1.0.1", programs=ids, files=files)))
    print(out, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("root", "base", "release", "jit"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    args.root.mkdir()
    for name in ("release", "control"):
        run(args.root / name, args.base.resolve(), args.release.resolve(), args.jit.resolve(), name == "control")
