"""Check the deployed project traversal separately from the historical LSP probes."""
import json
from pathlib import Path

from xumi_tools.coverage import require, unique
from ..stage90memory import HERE as MEMORY
from ..stage90memory.review import check
from ..stage90resident import fingerprint
from ..stage90resident.review import review as review_windows
from ..stage90reuse.review import read

HERE = Path(__file__).resolve().parent
CPUS = dict(plain=4, objects=5)
# The 90c runner records four additional directories. Both hashes refer to 91c4fac9.
SOURCES = "d05d2172969a8227992c0a3f5cf07da871296025e62ac35edc841db11e3fa668"
WINDOW_SOURCES = "ac5e82c1ab9dfe97aff18ac9a25e3f6cd584de13562d234d7d7bcae142078b2c"


def load(directory, modes):
    return {mode: json.loads((directory / f"{mode}.json").read_bytes(), object_pairs_hook=unique)
            for mode in modes}


def memory(rows):
    result = {}
    plain = rows["plain"]
    for mode, cpu in CPUS.items():
        row = rows[mode]
        require(row["cpu"] == cpu and fingerprint(row["sources"]) == SOURCES
                and row["python"] == plain["python"] and row["system"] == plain["system"],
                "wrong CPU, sources or runtime")
        result[mode] = check(row, mode)
    require(not any(result["objects"]["visits"]), "recursive closures survived")
    return result


def resident(windows, plain):
    for window in windows:
        inputs = window["inputs"]
        require(fingerprint(inputs["sources"]) == WINDOW_SOURCES
                and inputs["python"] == plain["python"] and inputs["machine"] == plain["system"]
                and all(inputs["sources"][k] == v for k, v in plain["sources"].items()),
                "wrong window sources or runtime")
    return review_windows(windows)


def review(directory):
    rows = load(directory / "memory", CPUS)
    current = memory(rows)
    paired = resident(read(directory / "resident"), rows["plain"])
    history = load(MEMORY / "rc2", (*CPUS, "flat"))
    return dict(historical_memory={k: check(row, k) for k, row in history.items()},
                memory=current, resident=paired)
