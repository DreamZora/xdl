"""Reconstruct output logs from the 40b transaction oracle and pin faults alone."""
from hashlib import sha256
import re

from xumi_tools.timing import LIBRARIES, TYPICAL
from ..stage30c.measure import load
from ..stage40b import HERE, OUTPUTS, reference, require, schedule


def faults(rows, lag):
    """Predict the first changes from the burst and the first four stalled requests."""
    high = 1 << 64
    single = next(i for i, (group, p) in enumerate(rows, 1)
                  if group == "continuous" and p["req"] == high)
    blocked = next(i for i, (group, _) in enumerate(rows, 1) if group == "blocked")
    first, second = rows[blocked-1][1], rows[blocked][1]
    require(first["req"] == high and second["req"] == high >> 1 and
            all(p["offer"] and not p["ready_out"] for _, p in rows[blocked-1:blocked+3]),
            "expected four consecutive blocked requests")

    def after(cycle, **differences):
        return dict(event=2*cycle, cycle=cycle, phase="after", differences=differences)

    # With two stages a response is already visible at the fourth edge. With
    # three it just became visible, so only the upstream ready signal changes.
    wrong = dict(ready_in=[0, 1])
    if lag == 2:
        wrong.update(inflight=[4, 3], buffered=[1, 0], grant=[high, high >> 1],
                     tag_out=[first["tag_in"], second["tag_in"]])
    return {"msb": after(single+lag, grant=[high, 0], nonempty=[1, 0]),
            "ready": after(blocked+3, **wrong)}


def pin_digest(views):
    digest = sha256()
    widths = (1, 1, 4, 17, 1, 1, 1, 1)
    for event, pins in enumerate(views, 1):
        values = [f"{pins[key]:0{n}x}" for key, n in zip(OUTPUTS, widths, strict=True)]
        digest.update(f"{event} {' '.join(values)}\n".encode())
    return digest.hexdigest()


def corrupted(views, rows, first, lag, name):
    changed = views[:first["event"]]
    wrong = changed[-1].copy()
    for pin, (good, bad) in first["differences"].items():
        require(wrong[pin] == good and good != bad, f"wrong first {name} {pin}")
        wrong[pin] = bad
    changed[-1] = wrong
    if lag == 3 and name == "ready":
        # The fourth request fills the last slot, then the first response
        # leaves instead of being buffered. Expect the next visible payload.
        second = [pins for group, pins in rows if group == "blocked"][1]
        new = dict(wrong, tag_out=second["tag_in"], grant=second["req"])
        changed.extend((wrong, new))
    return changed


def verify(result, lag):
    """Check a stored replay report. The caller binds mapped.v to its STA report."""
    require(lag in (2, 3) and result["lag"] == lag, "wrong latency")
    rows = schedule()
    expected, stats = reference(rows, lag)
    prior = load(HERE/"results.json")["cases"][f"{lag}-normal"]
    require(result["events"] == len(expected) == 8792 and result["stats"] == stats,
            "wrong transaction coverage")
    files = result["files"]
    require(files["map.lib"] == LIBRARIES[TYPICAL] and
            all(files[name] == prior["files"][name] for name in ("stim.txt", "bench.sv")),
            "wrong model or inputs")
    require(result["trace"] == pin_digest(expected), "wrong normal trace")
    controls = result["faults"]
    require(set(controls) == {"msb", "ready"}, "missing fault")
    products = [files["cells.v"], files["mapped.v"]]
    for name, first in faults(rows, lag).items():
        control = controls[name]
        products.append(control["netlist"])
        require(type(control["changed_pins"]) is int and control["changed_pins"] > 0
                and control["first"] == first, f"wrong {name} injection or first difference")
        observed = corrupted(expected, rows, first, lag, name)
        require(control["events"] == len(observed) and control["trace"] == pin_digest(observed),
                f"wrong {name} coverage or trace")
    require(len(set(products)) == 4 and all(re.fullmatch("[a-f0-9]{64}", h) for h in products),
            "invalid or repeated netlist or model")
