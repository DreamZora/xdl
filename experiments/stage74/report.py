"""Offline checks and per-workload paired statistics."""
import gzip
import json
import math
from pathlib import Path
import re
from statistics import median
from tempfile import TemporaryDirectory

from ..stage7d.cases import SUITES
from ..stage7d.measure import digest
from ..stage74probe.verify import KEYS, timings
from ..stage74systems import LENGTHS
from . import FILES, TOOLS, order, fixtures


def names():
    return [k for group in (*SUITES.values(), LENGTHS) for k in group]


def require(test, message):
    if not test:
        raise ValueError(message)


def sha(text):
    return re.fullmatch("[0-9a-f]{64}", text) is not None


def metrics(row, n):
    expected = KEYS | {k+"_"+s for k in TOOLS for s in ("ns", "kib")}
    require(set(row) == expected and all(type(v) is int and v > 0 for v in row.values()),
            "invalid phase or peak RSS")
    timings(json.dumps({k: row[k] for k in KEYS}))
    values = row.copy()
    for key in ("cli", "session", "kernel"):
        values[key+"_per_s"] = int(n*1e9/row[key+"_ns"])
    for key, phases in [("dual_checked", ("sv", "v", "map", "dual")),
                        ("four_checked", ("sv", "v", "rtlil", "gates", "netmap", "four"))]:
        values[key+"_ns"] = sum(row[p+"_ns"] for p in phases)
        values[key+"_kib"] = max(row[p+"_kib"] for p in phases)
    return values


def percentiles(values):
    return [median(values), sorted(values)[math.ceil(.95 * len(values))-1]]


def summarize(data, rounds, index, paired):
    expected = [(r, key) for r in range(1, rounds+1)
                for key in (order(index, r) if paired else ["base"])]
    labels = ["base", "test", "repeat"] if paired else ["base"]
    samples = data["samples"]
    require([(s["round"], s["label"]) for s in samples] == expected, "incomplete schedule")
    columns = {label: {} for label in labels}
    for item in samples:
        m = metrics(item["values"], data["input"]["rows"])
        for k, v in m.items():
            columns[item["label"]].setdefault(k, []).append(v)
    # The paired spread is the median absolute relative deviation of the
    # repeated baseline from the other baseline in the same round.
    result = {}
    for k, base in columns["base"].items():
        stats = {label: percentiles(columns[label][k]) for label in labels}
        if paired:
            diff = lambda label: [(b/a-1)*100 for a, b in zip(base, columns[label][k], strict=True)]
            stats["delta_pct"] = round(median(diff("test")), 3)
            stats["noise_pct"] = round(median(map(abs, diff("repeat"))), 3)
        result[k] = stats
    return result


def validate(raw, strict=True):
    rounds, cases, cpus = raw["rounds"], raw["cases"], raw["cpus"]
    paired = "test" in raw["tools"]
    require(type(rounds) is int and rounds > 0 and (not strict or paired and rounds >= 7),
            "formal evidence requires at least seven pairs")
    require(set(raw["tools"]) == ({"base", "test"} if paired else {"base"}), "wrong labels")
    require(cpus and len(cpus) == len(set(cpus)) and all(type(v) is int and v >= 0 for v in cpus)
            and all(raw[k] for k in ("kernel", "processor", "python")), "missing platform")
    for tool in raw["tools"].values():
        require(sha(tool["compiler"]) and sha(tool["probe"]) and tool["version"], "binary identity")
    require(set(cases) == set(names()), "missing workload")
    report = {}
    for index, name in enumerate(names()):
        case = cases[name]
        require(case["cpu"] == cpus[index % len(cpus)], "wrong CPU")
        require(sha(case["fault"]["digest"]) and case["fault"]["mark"].startswith("E_MISMATCH: "),
                "missing first mismatch")
        require(set(case["files"]) == set(FILES)
                and all(e["bytes"] > 0 and sha(e["sha256"]) for e in case["files"].values()),
                "missing output")
        report[name] = summarize(case, rounds, index, paired)
    return report


def check(out, compiler=None, candidate=None):
    """A published comparison must include the independent supporting evidence."""
    raw = out / "runs.json.gz"
    data = json.loads(gzip.decompress(raw.read_bytes()))
    report = validate(data)
    require(json.loads((out / "summary.json").read_bytes()) ==
            dict(digest=digest(raw), cases=report), "archive or summary mismatch")
    with TemporaryDirectory() as tmp:
        for name, _, _, meta, _, _ in fixtures(Path(tmp), Path(__file__)):
            require(meta == data["cases"][name]["input"], f"{name} inputs changed")
    from .support import check as check_support
    check_support(out)
    if (out / "focus.json.gz").exists():
        from .focus import summarize as focused
        extra = json.loads(gzip.decompress((out / "focus.json.gz").read_bytes()))
        require(extra["tools"] == data["tools"] and focused(report, extra["runs"]) == extra["summary"],
                "wrong focused replay")
    if (out / "pair.json").exists():
        from .pair import summarize as cpu_pair
        pair = json.loads((out / "pair.json").read_bytes())
        require(pair["tools"] == {k: v["compiler"] for k, v in data["tools"].items()}
                and pair["vectors"] == data["cases"]["r8"]["input"]["checked"]
                and cpu_pair(pair["runs"]) == pair["summary"], "wrong dual-RTL or V1 trial")
    if (out / "process.json").exists():
        from .process import summarize as cpu_summary
        cpu = json.loads((out / "process.json").read_bytes())
        ids = {k: {role: info[role] for role in ("compiler", "probe")}
               for k, info in data["tools"].items()}
        require(cpu["tools"] == ids and cpu_summary(cpu) == cpu["summary"], "wrong CPU replay")
        r8 = cpu["cases"]["r8"]
        require(r8["identity"]["checked"] == data["cases"]["r8"]["input"]["checked"]
                and r8["sha256"] == data["cases"]["r8"]["input"]["trace"], "R8 input changed")
    for label, path in (("base", compiler), ("test", candidate)):
        if path is not None:
            require(digest(path) == data["tools"][label]["compiler"], f"wrong {label} binary")
    print(len(report), "workloads,", data["rounds"], "paired rounds checked")
