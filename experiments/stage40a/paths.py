"""Cross-check all min/max endpoints and retain slow-corner cell delays."""
import csv
from decimal import Decimal
import re

from xumi_tools.project import digest
from xumi_tools.timing import LIBRARIES, require
from ..stage35a.paths import HEADER, MODES
from ..stage35b.support import pairs
from . import WIDTH, RADIX

SLOW = "slow_1p08V_125C"


def trace(work, physical, support, point):
    """Follow a logical register pair through its actual slow-corner setup report."""
    start, end = point["start"], point["end"]
    a, b = physical[support.index((start, end))]
    log = (work/(SLOW+".log")).read_text()
    header = f"CHECK {a} {b} max\nOBSERVED {a} {b}\n"
    require(log.count(header) == 1, "E_TRACE", header)
    section = log.partition(header)[2].partition("\nCHECK ")[0]
    rows = re.findall(r"^\s*([\d.-]+)\s+([\d.-]+) [v^] (\S+) \((sg13g2_\w+)\)$", section, re.M)
    hops = [dict(pin=pin, cell=cell, delay_ns=delay) for delay, _, pin, cell in rows if not pin.endswith("/CLK")]
    require(hops and hops[0]["pin"] == a and hops[-1]["pin"] == b, "E_TRACE", header)
    slack, = re.findall(r"^\s*([\d.-]+)\s+slack \(\w+\)$", section, re.M)
    return dict(start=start, end=end, hops=hops, slack_ns=slack)


def read(work, view, corner):
    file = work/f"{corner}.tsv"
    require(digest(file) == view["table_sha256"], "E_DIGEST", file)
    expected = {(a, b, m) for a, b in pairs(WIDTH, RADIX, True) for m in MODES}
    values = {}
    with file.open(newline="") as stream:
        rows = csv.reader(stream, delimiter="\t")
        require(next(rows) == HEADER, "E_HEADER", file)
        for a, b, m, arrival, required, slack in rows:
            key = a, b, m
            require(key in expected and key not in values, "E_COVERAGE", key)
            values[key] = (int(arrival), int(required), Decimal(slack))
    require(len(values) == len(expected) == view["observed"], "E_COVERAGE", file)
    return values


def delta(old, new, mode):
    """Account separately for the first register boundary, the second and I/O."""
    groups = {"first": [], "second": []}
    io = 0
    for (a, b, m), prior in old.items():
        if m != mode:
            continue
        actual = new[a, b, m]
        if a.startswith("entry["):
            group = "first"
        elif a.startswith(("p1_", "m1_")):
            group = "second"
        else:
            require(prior == actual, "E_IO", (a, b, m))
            io += 1
            continue
        groups[group].append((actual[2]-prior[2], a, b, prior[2], actual[2]))

    def point(d, a, b, before, after):
        return dict(start=a, end=b, base_ns=str(before), candidate_ns=str(after), delta_ns=str(d))

    def summarize(changes):
        loss = min(changes)
        return dict(improved=sum(d > 0 for d, *_ in changes),
                    regressed=sum(d < 0 for d, *_ in changes),
                    unchanged=sum(d == 0 for d, *_ in changes),
                    largest_loss=point(*loss) if loss[0] < 0 else None,
                    fixed=[point(*r) for r in sorted(changes) if r[3] < 0 <= r[4]],
                    introduced=[point(*r) for r in sorted(changes) if r[3] >= 0 > r[4]])

    return dict(io_unchanged=io, **{k: summarize(changes) for k, changes in groups.items()})


def compare(root, base, candidate):
    fmt = base["fmt"]
    require(fmt == candidate["fmt"] and base["profile"] == "base", "E_CASE", fmt)
    results = {}
    for corner in LIBRARIES:
        old, new = [read(root/f"{fmt}-{r['profile']}", r["views"][corner], corner)
                    for r in (base, candidate)]
        results[corner] = {m: delta(old, new, m) for m in MODES}
    return results
