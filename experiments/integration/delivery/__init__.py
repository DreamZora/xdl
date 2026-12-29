"""Use one frozen build and the complete historical workload for delivery validation."""
from pathlib import Path

from ...stage72 import encode
from ...stage74 import digest
from ...stage74.report import require
from ...stage82delivery import read
from ...stage88generate.review import peaks as gen_peaks
from ...stage88release import STATIC
from ...stage88release.recheck import baseline
from ...stage88verify.review import peaks as verify_peaks
from .. import RECEIPT
from ..build import identity as build_identity

HERE = Path(__file__).resolve().parent


def identity(root):
    return build_identity(root, production=True)


def validate(data, *, production=True):
    build = read(HERE.parent / "production.json" if production else RECEIPT)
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


def peak_archive(root, *, production=True):
    path, series = root / "controls.json.gz", root / "series"
    controls = read(path)
    validate(controls, production=production)
    rss = read(series / "rss.json.gz")
    stamp = dict(controls=digest(path), peak=digest(series / "rss.json.gz"),
                 programs=controls["build"]["programs"])
    memory = peaks(rss, stamp["controls"])
    require(memory == read(series / "peaks.json.gz"), "wrong peaks")
    return stamp, rss, memory
