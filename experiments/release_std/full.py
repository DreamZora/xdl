"""Exercise the installed 1.0 compiler and the matching optional ORC against prior contracts."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
from unittest.mock import patch

from xumi_tools.coverage import require
from xumi_tools.project import encoded
from ..stage78.__main__ import run as cross
from ..stage83mig import audit, library
from . import HERE, digest
from .__main__ import verify

BASE = "3ce5676c5fca6ea6b6458741b53cf58985a843a4c4d7447a9ca09dbcdca2b32a"
VERSION = "1.0.0"


def check(record):
    stamps = record["library"]["programs"]
    require(stamps["baseline"] == BASE and len(set(stamps.values())) == 3, "program identities")
    require(record["library"] == audit.library(stamps), "stored or library suite")
    require(record["cross"] == audit.cross(stamps), "cross-feature suite")
    require(record["numeric"] == {n: library.reference(n, stamps) for n in library.WIDTH},
            "arithmetic suite")
    require(record["boundaries"] == dict(compiler=stamps["compiler"], catalog=digest(HERE / "catalog.json"),
                                         boundaries=digest(HERE / "boundaries.json")), "catalog or boundaries")
    return stamps


def suites(programs, out):
    # Only change the expected version label. Use one job inside each VVP suite
    # to avoid competing with the longest product. Check all inputs and results.
    with patch.object(library, "RC2", VERSION):
        replay = library.replay
        def serial_children(name, directory, tools, stamps, jobs):
            return replay(name, directory, tools, stamps, 1)
        with patch.object(library, "replay", serial_children):
            return library.full(programs, out, 3)


def run(programs, out):
    compiler = programs["compiler"]
    old = programs["baseline"]
    stamps = library.tools(programs)
    require(stamps["baseline"] == BASE, "wrong RC1")
    for program in (compiler, programs["orc"]):
        require(subprocess.check_output([program, "--version"], text=True).strip() == f"xdl {VERSION}",
                "not a release executable")
    out.mkdir(parents=True)
    with ThreadPoolExecutor(2) as executor:
        initial = executor.submit(suites, programs, out / "stdlib")
        arithmetic = executor.submit(library.numeric, programs, out / "width")
        edges = verify(compiler, compiler.parent)
        combo = cross(compiler, old, compiler.parent / "stdlib", out / "cross")
        result = dict(boundaries=edges, cross=combo, library=initial.result(), numeric=arithmetic.result())
    require(check(result) == stamps == library.tools(programs), "programs changed")
    (out / "results.json").write_bytes(encoded(result))
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("compiler", "orc", "baseline", "out"):
        cli.add_argument("--" + key, type=Path, required=True)
    opts = cli.parse_args()
    programs = {name: getattr(opts, name).resolve(strict=True) for name in ("compiler", "orc", "baseline")}
    print(check(run(programs, opts.out.resolve())))
