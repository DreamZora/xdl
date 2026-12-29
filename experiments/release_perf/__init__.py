"""Compare actual private-release binaries against the previously validated 3aaec237 build."""
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..integration.build import FINAL
from ..stage72 import require
from ..stage74 import digest
from ..stage83legacy import read
from ..stage87decode import Fixture
from ..stage87decode.checks import limits
from ..stage87mixed import CASES, fixture
from ..stage87mixed.__main__ import sample
from ..stage87mixed.checks import fingerprints, sequence

HERE = Path(__file__).resolve().parent
BASE = read(FINAL)["programs"]["B"]
PINNED = dict(base=BASE, repeat=BASE,
              fast="c9aae0c8017465782528d9f90514e0f48e66c842c454067d98d0e266e18257f2",
              llvm="9c78efc513818c678b00ca9d4669b882a0350ceab9f960ee01a8ecda3c395719")
ENGINES = {"pipe": "orc", "alu": "orc", "narrow": "orc", "mixed": "reject",
           "event": "interpreter", "held": "interpreter"}


def programs(base, release, llvm):
    return dict(base=base, repeat=base, fast=release, llvm=llvm)


def identity(tools):
    hashes = {k: digest(v) for k, v in tools.items()}
    require(hashes == PINNED, "unexpected compiler build")
    for name, path in tools.items():
        version = "1.0.0-rc.2" if name in ("base", "repeat") else "1.0.0"
        require(subprocess.check_output([path, "--version"]) == f"xdl {version}\n".encode(),
                "program version")
        elf = subprocess.check_output(["readelf", "-d", "-l", path])
        if name == "llvm":
            require(b"libLLVM" in elf, "missing LLVM runtime")
        else:
            require(b"NEEDED" not in elf and b"INTERP" not in elf, "expected static release")
    return hashes


def engine_checks(tools):
    """Compare both 1.0 paths to generated complete responses, including deliberate faults."""
    results = {}
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name in (*CASES, "narrow"):
            folder = root / name
            folder.mkdir()
            case = fixture(name, folder)
            results[name] = {}
            for label, engine in (("fast", "interpreter"), ("llvm", ENGINES[name])):
                steps = sequence(case, engine, controls=True, root=folder)
                results[name][label] = sample(folder, tools[label], steps, control=True)
        results["limits"] = limits(root, Fixture("pipe", root), Fixture("event", root), tools)
    return results


def verify_engines(result):
    reference = read(HERE.parent / "stage87decode/samples.json.gz")["limits"]
    require(set(result) == {*ENGINES, "limits"} and result["limits"] == reference, "engine boundaries")
    for name, engine in ENGINES.items():
        case = fixture(name)
        expected = {label: fingerprints(sequence(case, choice, controls=True))
                    for label, choice in (("fast", "interpreter"), ("llvm", engine))}
        require(result[name] == expected, "wrong engine or unexpected response")
    return sum(len(row) for key in ENGINES for row in result[key].values())
