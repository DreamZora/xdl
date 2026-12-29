"""Repeat only the complete dual-RTL path on the existing static 88d pair."""
from pathlib import Path
from unittest.mock import patch

from ..stage74.report import require
from ..stage79a import ORDERS
from ..stage82delivery import read
from ..stage83perf.report import environment
from ..stage88delivery import GENERATION, HERE as DELIVERY, inputs
from ..stage88release import groups, review as original
from ..stage88release.recheck import baseline

HERE = Path(__file__).resolve().parent
OLD = DELIVERY / "results"
LIMIT = 3
KEYS = {key: kind for key, kind in original.KEYS.items() if kind == "map"}


def frozen(source=GENERATION):
    previous = read(OLD / "review.json.gz")
    controls, stamp, stops = inputs(source, baseline()[0])
    require(not stops and all(previous[k] == v for k, v in stamp.items()),
            "not the original 88d build, inputs or memory series")
    return controls, stamp


def screen(row, index):
    """Check only the host, CPU assignment and waits, without comparing program speeds."""
    with patch.object(original, "KEYS", KEYS):
        commands = list(original.commands(row["runs"], ORDERS[:6]))
    require(len(commands) == 270, "incomplete window")
    for v in commands:
        require(v["private_core"] is True and v["affinity"] == [row["cpu"]] and v["cpu"] == row["cpu"]
                and all(type(v[k]) is int for k in ("wait", "wall", "cpu_ns"))
                and min(v["wall"], v["cpu_ns"]) > 0 and 0 <= v["wait"] <= v["wall"], "invalid sample")
    total = sum(v["wall"] for v in commands)
    maximum = 0
    for rows in row["runs"].values():
        for phases in groups("map").values():
            for role in "ABR":
                values = [r["values"][role][p] for r in rows for p in phases]
                maximum = max(maximum, sum(v["wait"] for v in values) / sum(v["wall"] for v in values))
    return environment(row, index, total, maximum)


def admitted(pair):
    require(len(pair) == 2 and pair[0]["policy"] == pair[1]["policy"], "incomplete or mixed pair")
    checks = [screen(row, i) for i, row in enumerate(pair)]
    return all(check["quiet"] for check in checks)
