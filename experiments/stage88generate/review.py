"""Check the unmodified workload, exact replies, identities and independent RSS records."""
from ..stage72 import encode
from ..stage74 import digest
from ..stage74.report import require
from ..stage83perf import RSS_ORDERS
from ..stage88release import groups
from ..stage88release.recheck import baseline
from ..stage88release.review import commands, KEYS
from . import PROGRAMS, SOURCES, PATCH


def validate(data):
    # Only the candidate, its sources and the additional patch may differ.
    expected, _ = baseline()
    build = expected["build"]
    build.update(programs=PROGRAMS, sources=SOURCES, verifier=build["patch"], patch=digest(PATCH))
    expected["edges"]["programs"] = list(PROGRAMS.values())
    require(encode(data) == encode(expected), "changed controls, replies or build")


def peaks(rss, token):
    require(rss["controls"] == token and rss["cpu"] == 2, "wrong peak inputs")
    raw = rss["runs"]
    samples = list(commands(raw, RSS_ORDERS))
    require(len(samples) == 378 and all(type(v) is int and v > 0 for v in samples), "invalid peak")
    stops = []
    summary = {}
    for key, rows in raw.items():
        mapping = KEYS[key]
        workload = groups(mapping)
        # Only delivery and netmap generation need an extra aggregate name.
        for phase in rows[0]["values"]["A"]:
            workload.setdefault(phase, (phase,))
        for group, phases in workload.items():
            values = {k: max(row["values"][k][p] for p in phases for row in rows) for k in "ABR"}
            name = key + "/" + group
            summary[name] = values
            if 10 * values["B"] > 11 * max(values["A"], values["R"]):
                stops.append(name + " regression")
            if mapping == "netmap" and group in ("netmap", "verify", "reordered", "tables"):
                if 5 * values["B"] > 4 * min(values["A"], values["R"]):
                    stops.append(name + " target")
    return dict(controls=token, count=len(samples), stops=stops, peak_kib=summary)
