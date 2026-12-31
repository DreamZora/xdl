"""Trace the largest slow setup loss of each format back to its source loads."""
from collections import Counter
from decimal import Decimal
import re

from xumi_tools.timing import require
from ..stage30c import FORMATS
from ..stage30c.measure import load
from .paths import SLOW, read


def capacitance(library, cell, pin):
    # Only the fixed SG13G2 slow file accepted by the runner, not a Liberty parser.
    require("capacitive_load_unit (1,pf);" in library, "E_UNIT", cell)
    block = library.split(f"  cell ({cell}) {{\n")[1].partition("\n  }")[0]
    section = block.split(f"    pin ({pin}) {{\n")[1].partition("\n    }")[0]
    value, = re.findall(r"^      capacitance : ([\d.]+);$", section, re.M)
    return str(Decimal(value)*1000)


def inspect(work, row, point):
    start, end = point["start"], point["end"]
    a, r, slack = read(work, row["views"][SLOW], SLOW)[start, end, "max"]
    top = load(work/"cells.json")["modules"]["Probe"]
    label, bit = start[:-1].split("[")
    net = top["netnames"][label]["bits"][int(bit)]
    critical = {h["pin"].partition("/")[0] for h in row["slow_setup"]["base_pair"]["hops"]}
    sinks = []
    for name, cell in top["cells"].items():
        for pin, bits in cell["connections"].items():
            if bits == [net] and cell["port_directions"][pin] == "input":
                sinks.append((cell["type"], pin, name, name in critical))
    return dict(arrival_fs=a, required_fs=r, slack_ns=str(slack), fanout=len(sinks)), sinks


def collect(root, rows, changes, model):
    library = model.decode()
    results = {}
    for fmt in FORMATS:
        groups = changes[fmt+"-size"][SLOW]["max"]
        losses = [groups[k]["largest_loss"] for k in ("first", "second") if groups[k]["regressed"]]
        if not losses:
            continue
        point = min(losses, key=lambda p: Decimal(p["delta_ns"]))
        result = {k: point[k] for k in ("start", "end", "delta_ns")}
        observations = {p: inspect(root/f"{fmt}-{p}", rows[fmt, p], point) for p in ("base", "size")}
        for p, other in (("base", "size"), ("size", "base")):
            data, sinks = observations[p]
            unchanged = Counter(s[:2] for s in observations[other][1])
            changed = []
            for cell, pin, name, shared in sinks:
                if unchanged[cell, pin]:
                    unchanged[cell, pin] -= 1
                else:
                    changed.append(dict(cell=cell, pin=pin, instance=name, on_base_pair=shared,
                                        capacitance_ff=capacitance(library, cell, pin)))
            result[p] = dict(**data, changed=changed)
        results[fmt] = result
    return results
