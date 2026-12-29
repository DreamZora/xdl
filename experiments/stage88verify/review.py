"""Check the compact verifier against the 88d controls and recompute the peak decisions."""
from ..stage72 import encode
from ..stage74 import digest
from ..stage74.report import require
from ..stage82delivery import read
from ..stage88generate import HERE as ORIGINAL
from ..stage88generate.review import peaks as grouped, validate as freeze
from . import PROGRAMS, SOURCES, PATCH


def validate(data):
    old = read(ORIGINAL / "results/controls.json.gz")
    freeze(old)
    old["build"].update(programs=PROGRAMS, sources=SOURCES, compact=digest(PATCH))
    old["edges"]["programs"] = list(PROGRAMS.values())
    require(encode(data) == encode(old), "changed inputs, output, programs or first error")


def peaks(rss, token):
    # Same command validation and grouping. The 20% improvement criterion
    # applies to delivery and the three verifier cases, not to generation.
    report = grouped(rss, token)
    stops = []
    for name, values in report["peak_kib"].items():
        _, mapping, phase = name.split("/")
        if phase == "emit":  # same command as phase == mapping
            continue
        if 10 * values["B"] > 11 * max(values["A"], values["R"]):
            stops.append(name + " regression")
        if mapping == "netmap" and phase in ("delivery", "verify", "reordered", "tables"):
            if 5 * values["B"] > 4 * min(values["A"], values["R"]):
                stops.append(name + " target")
    report["stops"] = stops
    return report
