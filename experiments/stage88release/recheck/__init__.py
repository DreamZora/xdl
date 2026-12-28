"""A single, admission-gated time-only repeat of the original static comparison."""
from pathlib import Path

from ...stage74 import digest
from ...stage74.report import require
from ...stage78perf import choose
from ...stage82cpu import CORES
from ...stage82delivery import read
from .. import HERE as ORIGINAL
from ..review import inspect, validate

HERE = Path(__file__).resolve().parent
FIRST = ORIGINAL / "results"
TOKEN = "2c271e08c344b837b548e9ede7444aae04f89d88df8e9548c3f6b17b5c02ba20"
PEAK = "57246e11bd31e3e5fca0220f69961178da2c84cdbb139bf8dff81d563528d211"
HISTORY = "c2e78fdc34833e2b618041f977bed48c89300749c13098f942b7f1db37867a3b"


def baseline():
    require(digest(FIRST / "controls.json.gz") == TOKEN
            and digest(FIRST / "series/rss.json.gz") == PEAK
            and digest(FIRST / "series/summary.json.gz") == HISTORY, "wrong first series")
    controls = read(FIRST / "controls.json.gz")
    validate(controls)
    old = inspect(FIRST)
    require(len(old) == 26, "historical decision changed")
    return controls, old


def admission(env):
    # Reuse the original survey checks. Core occupancy remains a reporting
    # condition. The additional gate has an inclusive load limit.
    choose(env)
    require(all(g in env["groups"] for g in CORES), "wrong topology")
    samples = [s for part in env["windows"] for s in part["samples"]]
    require(all(s["load1"] >= 0 for s in samples), "invalid load")
    maximum = max(s["load1"] for s in samples)
    tools = sorted({p for s in samples for p in s["processes"]})
    missing = sum(s["unreadable"] for s in samples)
    return dict(max_load=maximum, tools=tools, unreadable=missing,
                admitted=maximum <= 8 and not tools and missing == 0)
