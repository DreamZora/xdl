"""Check the unmodified workload, exact replies, identities and independent RSS records."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from ..stage72 import encode
from ..stage74 import digest
from ..stage74.report import require
from ..stage82delivery import read
from ..stage83perf import RSS_ORDERS
from ..stage88release import groups
from ..stage88release.recheck import baseline
from ..stage88release.review import commands, KEYS
from . import HERE, PROGRAMS, SOURCES, PATCH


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
        # Retain original per-command names alongside the delivery/emit groups.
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

# Probe programs cannot substitute for the release programs or vice versa.
PROBES = {
    "A": ("44d88b2b041ce8360dc7f5387192b3d69f8fd20243d5fcfed8e4feb48c452fef",
          "102ac8866037a953b32a891e3c36090bccab0756b7551461354b85c6f471f781"),
    "B": ("711540e8c3e3d17c0dd1f1f789616e9031a81a8106db61b82a2a31106eb59f61",
          "7ee66d5809779aef52e3d488c3d84ffeef79e7c463877c05b687ad3a9c00a301"),
}
EVENTS = {
    "n4b": "a8d73b9051365c71aedc220f63a4b63b7889f8966d0d7c0a4c9b2604954c0dbe",
    "r6c": "8d44b2f120293b4e29e3fb6833d199dbfbdc15f478e8dcdcf3abaa7b917e780f",
    "r8": "79778de3572133b80f65eac918a640058b06f4ec16906d94c9977c5b8469b433",
}
BOUNDARY = "899eb26cbba77f3d7800e22f6a90b0ab33e021d598c477b228746e97abea77e2"


def probes(raw, systems):
    require(raw.keys() == PROGRAMS.keys(), "probe programs")
    result = {}
    for role, data in raw.items():
        require((data["source"], data["program"]) == PROBES[role]
                and data["cases"].keys() == systems.keys(), "wrong probe inputs")
        for name, case in data["cases"].items():
            seq = case["samples"]
            order = [event for event, _, _ in seq]
            require(sha256(encode(order)).hexdigest() == EVENTS[name], "wrong event order")
            require(case["output"] == systems[name]["files"]["netmap"], "wrong probe artifact")
            require(all(type(rss) is int and type(high) is int and high >= rss > 0
                        for _, rss, high in seq), "invalid RSS")
            # VmHWM can move backwards in /proc snapshots. Record the anomaly,
            # never substitute either field for the independent process peak.
            result[name + "/" + role] = dict(
                samples=len(seq), rss=[seq[i][1] for i in (0, len(seq)//2 - 1, -2, -1)],
                hwm_reversals=sum(a[2] > b[2] for a, b in zip(seq, seq[1:])),
            )
    return result


def inspect(root):
    path = root / "controls.json.gz"
    data = read(path)
    validate(data)
    check = read(root / "boundary.json.gz")
    require(sha256(encode(check)).hexdigest() == BOUNDARY, "changed RAM or session replies")
    snapshots = probes(read(root / "probe.json.gz"), data["systems"])
    series = root / "series"
    summary = peaks(read(series / "rss.json.gz"), digest(path))
    require(encode(summary) == encode(read(series / "peaks.json.gz")), "changed peak summary")
    return dict(probe=snapshots, **summary)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path, nargs="?", default=HERE / "results")
    args = cli.parse_args()
    print(json.dumps(inspect(args.root), indent=2))
