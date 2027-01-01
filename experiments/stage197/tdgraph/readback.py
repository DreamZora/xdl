"""Compare directed TD resource reports and routed connections without exporting the tables."""
from collections import Counter
from io import StringIO
import json
from pathlib import Path
import re

if not __package__:
    from controls import hardware, truth, FIRST, reject
    from frames import check


REFERENCE = (1, 56, 2, 57)
WINDOW = (0, 41, 2, 59)
DEVICE = (0, 0, 40, 71)
LOCATION = re.compile(r"x(\d+)y(\d+)_\w+")


def inside(x, y, bounds):
    left, bottom, right, top = bounds
    return left <= x <= right and bottom <= y <= top


def graph(lines, bounds, retain):
    """Count all rows, retaining only adjacency needed for the next smaller rectangle."""
    header = [next(lines, "").strip() for _ in range(4)]
    check(header == ["Total Number of Objects:649774", "Total Number of Clock Objects:3286",
                     "Total Number of Non-Clock Objects:646488", "Dr Objects:"], "device counts")
    sources, targets, sinks, cells = set(), set(), set(), set()
    kept = {}
    multiplicity = Counter()
    loops = 0
    for line in lines:
        name, sep, tail = line.partition(":")
        loc = LOCATION.fullmatch(name)
        check(sep and loc, "source format")
        x, y = map(int, loc.groups())
        check(inside(x, y, bounds), "source out of bounds")
        check(name not in sources, "duplicate source")
        sources.add(name)
        cells.add((x, y))
        successors = tail.split()
        if not successors:
            sinks.add(name)
        targets.update(successors)
        multiplicity.update(Counter(successors).values())
        loops += successors.count(name)
        if inside(x, y, retain):
            kept[name] = tuple(sorted(successors))
    check(sources and targets, "empty graph")
    left, bottom, right, top = bounds
    check(len(cells) == (right - left + 1) * (top - bottom + 1), "missing cell")
    missing = targets - sources
    if bounds == DEVICE:
        check(len(sources) == 649774 and not missing, "device closure")
    else:
        for target in missing:
            loc = LOCATION.fullmatch(target)
            check(loc and not inside(*map(int, loc.groups()), bounds), "missing in-window source")
    stats = dict(cells=len(cells), rows=len(sources), no_inputs=len(sources - targets),
                 no_outputs=len(sinks), isolated=len(sinks - targets), self_arcs=loops,
                 arcs=sum(n * count for n, count in multiplicity.items()),
                 directed_pairs=sum(multiplicity.values()), multiplicity=dict(multiplicity),
                 external_targets=len(missing))
    if retain == bounds:
        stats["external_arcs"] = sum(t not in sources for row in kept.values() for t in row)
    return sources, missing, kept, stats


def compare(lines, bounds, projection):
    sources, missing, rows, stats = graph(lines, bounds, bounds)
    check(sources == projection.keys(), "source projection")
    check(rows == projection, "directed multiset")
    return missing, rows, stats


def routes():
    def body(file):
        text = Path(file).read_text()
        check(text.count("Pnl Version: 2.0") == 1, "PNL version")
        return text.split("Pnl Version: 2.0")[1]

    text = body("/sample/td/design.pnl")
    check(text == body("/prior.pnl"), "PNL body")
    for field in ("part eagle_s20;", "package EG4S20NG88;", "speed NA;"):
        check(text.count(field) == 1, "PNL part")
    nets = re.findall(r"^\s*net\s+(\S+).*?^\s*route\s*\{([^}]*)\}", text, re.M | re.S)
    expected = {k + "_dup_1": n for k, n in zip("abcdy", [6, 5, 5, 4, 8], strict=True)}
    expected["_al_n0"] = 17
    check(len(re.findall(r"^\s*net\s+", text, re.M)) == len(nets) == len(expected)
          and set(dict(nets)) == set(expected), "six nets")
    paths = {}
    for name, part in nets:
        entries = part.strip().split(";")
        check(entries.pop() == "" and len(entries) == expected[name], "PNL pair count")
        pairs = []
        for item in entries:
            fields = [s.strip() for s in item.split(",")]
            check(len(fields) == 2 and all(re.fullmatch(r"x\d+y\d+\.[\w.\[\]]+", s)
                                          for s in fields), "PNL pair format")
            pairs.append(tuple(s.replace(".", "_", 1) for s in fields))
        paths[name] = pairs
    return paths


def trace(path, rows, device):
    # Follow the destination of each used transition, not a guessed alias for its far end.
    check(path[0][0] not in device and path[-1][1] not in device, "pin boundary")
    vertices = [t for _, t in path[:-1]]
    check(all(v in rows for v in vertices), "path coverage")
    direct = 0
    for previous, (source, target) in zip(vertices[:-1], path[1:-1], strict=True):
        check(rows[previous].count(target) == 1, "directed hop")
        check(source == previous or source not in device, "conflicting source")
        direct += source == previous
    check(vertices[-1] == path[-1][0], "pin attachment")
    return dict(pairs=len(path), direct=direct, via_previous=len(path)-2-direct, pin_boundary=2)


def constant(path, rows, device):
    # Branch order does not define a path. Check the eight drive and sink records as sets.
    drives = [(s, t) for s, t in path if s not in device and t in rows]
    sinks = [(s, t) for s, t in path if s in rows and t not in device]
    links = [(s, t) for s, t in path if s in rows and t in rows]
    check(len(drives) == len(sinks) == 8 and len(links) == 1, "constant branches")
    check(len({s for s, _ in drives}) == 1 and len({t for _, t in sinks}) == 8, "constant ends")
    source, target = links[0]
    starts = {t for _, t in drives}
    ends = {s for s, _ in sinks}
    check(len(starts) == len(ends) == 8 and starts - ends == {source}
          and ends - starts == {target} and rows[source].count(target) == 1, "constant bridge")
    return dict(pairs=17, direct=1, missing_driver=8, pin_boundary=8)


def faults(reference, projection, paths, rows, device):
    # Mutate in memory only. The unedited projection comes from a separate, larger report.
    lines = reference.splitlines(keepends=True)
    index = next(i for i, line in enumerate(lines[4:], 4)
                 if len(line.split()) != len(set(line.split())))
    fields = lines[index].split()
    fields.remove(next(x for x, n in Counter(fields).items() if n > 1))
    lost = lines.copy()
    lost[index] = "\t".join(fields) + "\n"
    targets = {t for row in projection.values() for t in row}
    unreferenced = next(i for i, line in enumerate(lines[4:], 4)
                        if line.partition(":")[0] not in targets)
    rejected = []
    for reason, corrupt in (("duplicate source", lines + [lines[4]]),
                            ("missing in-window source", lines[:index] + lines[index+1:]),
                            ("source projection", lines[:unreferenced] + lines[unreferenced+1:]),
                            ("directed multiset", lost), ("empty graph", lines[:4])):
        rejected.append(reject(reason, compare, iter(corrupt), REFERENCE, projection))
        compare(StringIO(reference), REFERENCE, projection)

    b, c = paths["b_dup_1"], paths["c_dup_1"]
    for path, i, other, j in ((b, 2, c, 1), (c, 1, b, 2)):
        start, end = path[i][1], path[i+1][1]
        check(start not in rows[end], "asymmetric turn")
        reversed_rows = rows.copy()
        reversed_rows[start] = tuple(t for t in rows[start] if t != end)
        reversed_rows[end] = (*rows[end], start)
        reject("directed hop", trace, path, reversed_rows, device)
        rejected.append("reverse turn")
        trace(path, rows, device)
        check(other[j+1][1] not in rows[start], "distinct turn")
        swapped = path.copy()
        swapped[i+1] = (path[i+1][0], other[j+1][1])
        reject("directed hop", trace, swapped, rows, device)
        rejected.append("crossed turn")
        trace(path, rows, device)
    detached = b.copy()
    detached[-1] = (c[-1][0], b[-1][1])
    rejected.append(reject("pin attachment", trace, detached, rows, device))
    trace(b, rows, device)
    return rejected


def audit():
    sample = Path("/sample")
    hardware(sample, truth(FIRST))
    with (sample / "td/x0y0_x40y71_dr_object.dmp").open() as f:
        device, _, projection, full = graph(f, DEVICE, WINDOW)
    with (sample / "td/x0y41_x2y59_dr_object.dmp").open() as f:
        outside, rows, window = compare(f, WINDOW, projection)
    check(outside <= device, "window closure")
    small = {name: row for name, row in rows.items()
             if inside(*map(int, LOCATION.fullmatch(name).groups()), REFERENCE)}
    reference = Path("/reference.dmp").read_text()
    outside, _, old = compare(StringIO(reference), REFERENCE, small)
    check(outside <= device, "reference closure")
    check((old["rows"], old["arcs"], old["multiplicity"][2]) == (876, 12704, 256),
          "reference totals")
    paths = routes()
    verified = {pin: trace(paths[pin+"_dup_1"], rows, device) for pin in "abcdy"}
    verified["constant"] = constant(paths["_al_n0"], rows, device)
    rejected = faults(reference, small, paths, rows, device)
    return dict(clock_objects=3286, nonclock_objects=646488, per_row_class="unreported",
                device=full, window=window, reference=old, routes=verified, rejected=rejected,
                restored=True, switch_identity="unknown", programming_fields="unknown")


def main():
    import argparse
    import os
    import subprocess
    from ...evidence_output import save_report
    from ..td.__main__ import BOX

    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("sample", "prior", "reference", "out"):
        cli.add_argument("--" + name, type=Path, required=True)
    args = cli.parse_args()
    os.umask(0o077)
    args.out.mkdir()
    here = Path(__file__).resolve()
    mounts = ["--ro-bind", here, "/reader.py",
              "--ro-bind", here.parent.parent / "td/frames.py", "/frames.py",
              "--ro-bind", here.parent.parent / "tdtruth/readback.py", "/controls.py",
              "--ro-bind", args.prior.resolve(), "/prior.pnl",
              "--ro-bind", args.reference.resolve(), "/reference.dmp",
              "--ro-bind", "/usr/bin", "/usr/bin", "--ro-bind", "/usr/lib", "/usr/lib",
              "--ro-bind", "/usr/lib64", "/usr/lib64", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64", "--chdir", "/tmp"]
    for name in ("td.log", "td/gate.area", "td/route.area", "td/gate.v", "td/route.v",
                 "td/route.sdf", "td/design.pnl", "td/x0y41_x2y59_dr_object.dmp",
                 "td/x0y0_x40y71_dr_object.dmp"):
        mounts.extend(["--ro-bind", args.sample.resolve() / name, "/sample/" + name])
    run = subprocess.run([*BOX, *mounts, "/usr/bin/python3", "-SB", "/reader.py"],
                         env={"PATH": "/usr/bin:/bin"}, stdin=subprocess.DEVNULL,
                         text=True, capture_output=True, timeout=120)
    save_report(args.out / "report.json", run.stdout)
    save_report(args.out / "diagnostics.log", run.stderr)
    print("TD graph audit exit", run.returncode)
    return run.returncode


if __name__ == "__main__":
    if __package__:
        raise SystemExit(main())
    if __file__ != "/reader.py":
        raise SystemExit("run python3 -B -m experiments.stage197.tdgraph.readback")
    print(json.dumps(audit(), indent=2))
