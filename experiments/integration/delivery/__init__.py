"""Use one frozen build and the complete historical workload for delivery validation."""
from pathlib import Path
import subprocess

from ...stage72 import encode
from ...stage74 import digest
from ...stage74.report import require
from ...stage82delivery import read
from ...stage88generate.review import peaks as gen_peaks
from ...stage88release import STATIC
from ...stage88release.build import binary
from ...stage88release.recheck import baseline
from ...stage88stream.__main__ import source
from ...stage88verify.review import peaks as verify_peaks

HERE = Path(__file__).resolve().parent
BUILD = HERE.parent / "build.json"


def identity(root):
    info = read(BUILD)
    for role in "AB":
        exe = binary(root, role)
        require(source(root / role) == info["sources"][role]
                and digest(exe) == info["programs"][role], "wrong sources or compiler")
        elf = subprocess.check_output(["readelf", "-dl", exe])
        require(b"INTERP" not in elf and b"NEEDED" not in elf, "not static")
    return info


def validate(data):
    build = read(BUILD)
    require(build["programs"]["A"] == STATIC and build["programs"]["B"] != STATIC, "wrong comparison")
    original, _ = baseline()
    original["build"] = build
    original["edges"]["programs"] = [build["programs"][k] for k in "AB"]
    require(encode(data) == encode(original), "changed artifact, inputs or CLI replies")


def peaks(rss, token):
    generated = gen_peaks(rss, token)
    measured = verify_peaks(rss, token)
    measured["stops"] = sorted(set(measured["stops"]) | set(generated["stops"]))
    return measured
