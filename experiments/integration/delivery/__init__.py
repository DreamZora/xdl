"""Use one frozen build and the complete historical workload for delivery validation."""
from pathlib import Path

from ...stage72 import encode
from ...stage74.report import require
from ...stage82delivery import read
from ...stage88generate.review import peaks as gen_peaks
from ...stage88release import STATIC
from ...stage88release.recheck import baseline
from ...stage88verify.review import peaks as verify_peaks
from .. import RECEIPT
from ..build import identity

HERE = Path(__file__).resolve().parent


def validate(data):
    build = read(RECEIPT)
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
