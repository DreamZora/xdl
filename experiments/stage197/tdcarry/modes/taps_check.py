"""Independent E7 disconnection: a zero code is not self-authenticating."""
from collections import Counter
import json
from pathlib import Path
import tomllib

from controls_check import sample, values
from e7_check import GROUND, active, output
from frames import check, parse
from pins import at, changes
from variants import RIPPLE, TAPS, disconnect


def paired(tag, x, locate, fields, report, learned=None):
    plan = Path("/plan/taps", tag+"_base", tag+"_base.pnl").read_text()
    images = {name:sample("taps", tag+"_"+name, disconnect(plan, x, rows)) for name, rows in TAPS.items()}
    base = images["base"]
    check(base == images["restore"], "recovery")
    fixed = {}
    for i in (1, 2, 3):
        offset = locate(f"x{x}y{i}z0")[0]
        for z in ("2", "3"):
            fixed.update(values(fields[z], offset, RIPPLE))
    check(len(fixed) == 60, "ripple controls")
    if learned is None:
        start = locate(f"x{x}y1z0")[0]
        learned = {addr-start:(at(base, addr), at(images["a"], addr)) for addr in changes(base, images["a"])}
    for label, rows in TAPS.items():
        image = images[label]
        check(all(at(image, pos) == v for pos,v in fixed.items()), "changed mode")
        expected = set()
        for y in (1, 2, 3):
            origin = locate(f"x{x}y{y}z0")[0]
            for delta, (on, off) in learned.items():
                address = origin+delta
                check(address not in fixed and on != off, "field ownership")
                if y in rows:
                    expected.add(address)
                check(at(image, address) == (off if y in rows else on), "wrong ground value")
        check(changes(base, image) == expected, "wrong E7 differences")
        report[label] = len(expected)
    return learned


def inspect(cases, grid, tests):
    stats = {label:Counter(false_ground=0, missed_ground=0, false_idle=0) for label in tests}
    count = Counter()
    for name in cases:
        frames = parse(Path("/samples", name+".bit").read_bytes(), name.split("/")[0])
        src = active(Path("/samples", name+".pnl").read_text())
        check(src.keys() <= grid.keys(), "unknown E7 site")
        count["contacts"] += len(src)
        count["inactive"] += len(grid)-len(src)
        count["ground"] += sum(v == GROUND for v in src.values())
        for pos, origin in grid.items():
            for label, code in tests.items():
                hit = all(at(frames, origin+d) == v for d, v in code.items())
                if src.get(pos) == GROUND:
                    stats[label]["missed_ground"] += int(not hit)
                elif hit:
                    stats[label]["false_idle" if pos not in src else "false_ground"] += 1
    return dict(layouts=len(cases), **count, checks=stats)


def residual(summary, locate, fields):
    changed = paired("hand", 2, locate, fields, summary.setdefault("hand", {}))
    paired("other", 3, locate, fields, summary.setdefault("other", {}), changed)
    controls = {offset for opts in fields["3"].values() for offset, _ in next(iter(opts.values()))}
    previous = {d:next(v for src, v in code if tuple(src) == GROUND) for _, d, code in output("observed")}
    partial = {d:v for d,v in previous.items() if d not in controls}
    measured = {d:on for d,(on, _) in changed.items()}
    check(len(partial) == 3 and len(previous) == 9 and set(measured).isdisjoint(controls) and
          all(partial[d] == v for d, v in measured.items() if d in partial), "coincidence")
    tests = dict(previous=previous, partial=partial, measured=measured, union=(partial | measured))
    summary["bits"] = {k:len(t) for k,t in tests.items()}
    ties = tomllib.loads(Path("/ties.toml").read_text())
    used = {w["bit"]:int(w["value"]) for obj in ties["sites"] + ties["switches"]
            for w in obj.get("writes", [])}
    used.update(dict.fromkeys(ties["modes"]["ten"]["nodes"][0]["offsets"]))
    carried = {}
    for i in (1, 2, 3):
        base = locate(f"x3y{i}z0")[0]
        carried["segment"+str(2*i-1)] = [[base+d, v] for d, v in measured.items() if d not in partial]
    extras = {p:v for rows in carried.values() for p,v in rows}
    summary.update(other_locations=len(extras), overlap=len(used.keys() & extras.keys()))
    grid = {(x,y):locate(f"x{x}y{y}z0")[0] for x in range(1, 40) if x % 8 for y in range(1, 71)}
    check(len(grid) == 2450, "grid")
    for group, size in (("middle",108), ("late",72), ("early",52)):
        cases = output(group)
        check(len(cases) == size, "layout count")
        summary[group] = inspect(cases, grid, tests)
    check(summary["middle"]["checks"]["partial"]["false_ground"] ==
          summary["late"]["checks"]["partial"]["false_ground"] == 3, "lost earlier counterexample")
    summary["unique_observed_ground"] = all(
        not any(summary[group]["checks"]["union"].values()) for group in ("early", "middle", "late"))
    if summary["unique_observed_ground"] and not summary["overlap"]:
        with Path("/out/extra.json").open("x") as dst:
            json.dump(carried, dst)
        with Path("/out/combined.json").open("x") as dst:
            json.dump(sorted(tests["union"].items()), dst)
