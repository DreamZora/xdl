"""Recompute native timing from the selected conductors and real physical pins."""
from argparse import ArgumentParser
from array import array
from collections import Counter, defaultdict
from functools import cache
import json
from mmap import ACCESS_READ, mmap
from pathlib import Path
from struct import Struct

from experiments.evidence_output import new_report, save_report

CLOCKS = {"CLK", "RCLK", "WCLK"}
OLD = "ram_old_256x16"
FALL = "ram_fall_256x16"
HOLD = "ram_hold_2048x10"
HOLD_HIGH = HOLD + ":we-high:mask-high"
STATE = {"dff", "registered_table", OLD, FALL, HOLD, HOLD_HIGH}
PRODUCT = "umul_8x8"


def check(ok, detail):
    if not ok:
        raise ValueError(detail)


def read(path):
    return json.loads(path.read_bytes())


def add(*values):
    return None if None in values else sum(values)


def check_composite(model, degree, structural, unknown):
    """Check every range against the physical fields, including unused switches."""
    size = 0
    for src, count in enumerate(degree):
        degree[src] = size
        size += count
    owners = bytearray(size)
    check(unknown == 7776, ("uncharacterized IOES arcs", unknown))
    for label, step, total in (("previous", -1, 324720), ("next", 1, 519552)):
        check(len(structural[step]) == total, ("unexpected structural arc count", label))
        for src, n in structural[step]:
            owners[degree[src] + n] = step + 2
        last = 0
        for start, count in model[label]:
            end = start + count
            check(start >= last and count > 0 and end <= size and
                  owners.count(step + 2, start, end) == count,
                  ("wrong or repeated structural range", label, start, count))
            owners[start:end] = bytes(count)
            last = end
        check(not any(owners), ("missing structural arcs", label))


def selected_switches(path, layouts, device):
    """Scan each database once. Retain only edges selected by any workload/seed."""
    wanted = defaultdict(set)
    for layout in layouts:
        for tree in layout["routes"].values():
            for wire, ordinal in tree:
                wanted[wire].add(ordinal)
    header = Struct("<4I")
    word = Struct("<I")
    model = device["timing"].get("composite")
    if device["revision"] == "peppercorn-1.15-worst_spd-composite-1":
        check(model is not None, "missing composite timing data")
    degree = array("I", [0]) * device["wires"]
    structural = {-1: [], 1: []}
    unknown = 0
    edges = {}
    with path.open("rb") as fd, mmap(fd.fileno(), 0, access=ACCESS_READ) as data:
        pos = 0
        while pos < len(data):
            src, dst, flags, count = header.unpack_from(data, pos)
            pos += header.size + count * 4
            n = degree[src]
            degree[src] += 1
            ps, step = flags & 0x7fffffff, 0
            if model is not None and not ps:
                # CCGM1A1: independently identify fixed SB_SML inversion and
                # SB_DRIVE by their actual bit fields, not converter labels.
                if count == 0 and flags >> 31:
                    step = -1
                elif count == 1 and 512 <= (word.unpack_from(data, pos - 4)[0] >> 1) % 896 < 752:
                    step = 1
                if step:
                    structural[step].append((src, n))
                else:
                    unknown += 1
            if src in wanted and n in wanted[src]:
                edges[src, n] = dst, ps, step
        check(pos == len(data) and len(edges) == sum(map(len, wanted.values())),
              "truncated database or missing selection")
    if model is not None:
        check(device["part"] == "ccgm1a1", "unexpected composite timing data")
        check_composite(model, degree, structural, unknown)
    return edges


def attribution(path):
    """Each selected sink must own the full pair on its own branch."""
    claims = {i: i + step for i, (_, _, step) in enumerate(path) if step}
    demand = Counter(claims.values())
    covered, missing = [], []
    for i, (hop, ps, _) in enumerate(path):
        if ps:
            continue
        owner = claims.get(i)
        if (owner is not None and 0 <= owner < len(path)
                and path[owner][1] > 0 and demand[owner] == 1):
            covered.append([hop, path[owner][0]])
        else:
            missing.append(hop)
    return covered, missing


def routes(cells, sites, layout, edges, drivers):
    """Propagate delays from actual placed output wires over one tree per net."""
    totals = {}
    for net, tree in layout["routes"].items():
        i, pin = drivers[int(net)]
        fanout = defaultdict(list)
        for hop in tree:
            dst, delay, step = edges[tuple(hop)]
            fanout[hop[0]].append((dst, hop, delay, step))
        todo = [(sites[i]["pins"][pin], 0, [])]
        while todo:
            wire, ps, path = todo.pop()
            check(wire not in totals, ("multiple drivers", wire))
            totals[wire] = int(net), ps, path
            for dst, hop, delay, step in fanout.pop(wire, []):
                todo.append((dst, ps + delay, path + [(hop, delay, step)]))
        check(not fanout, ("disconnected switches", net))
    result = {}
    for i, cell in enumerate(cells):
        for pin, net in cell["inputs"].items():
            j, source = drivers[net]
            wire = sites[i]["pins"][pin]
            owner, delay, path = totals[wire]
            check(owner == net, ("wrong driver", net, wire))
            covered, missing = attribution(path)
            result[i, pin] = {
                "net": net, "from": j, "from_pin": source, "to": i, "to_pin": pin,
                "wire": wire, "delay_ps": None if missing else delay,
                "switches": len(path), "missing": missing, "covered": covered,
            }
    return result


def clock_pin(cell, pin):
    if cell["kind"] not in (OLD, FALL):
        return "CLK"
    return "RCLK" if pin.startswith(("Q", "R")) else "WCLK"


def cell_arcs(cells, library):
    expected = {}
    for i, cell in enumerate(cells):
        kind = cell["kind"]
        model = library.get(kind, {})
        if kind in STATE:
            for src in cell["inputs"].keys() - CLOCKS:
                expected[i, "setup", src, clock_pin(cell, src)] = model.get("setup", {}).get(src)
            for dst in cell["outputs"]:
                expected[i, "tcq", clock_pin(cell, dst), dst] = model.get("tcq", {}).get(dst)
            continue
        sources = ["PAD"] if kind in ("input", "clock") else cell["inputs"]
        sinks = ["PAD"] if kind == "output" else cell["outputs"]
        for src in sources:
            table = model.get("comb", {}).get(src, {})
            for dst in sinks:
                # A high operand bit cannot affect a lower product bit. Physical
                # arcs beyond logical support must still be checked if present.
                if kind == PRODUCT and int(dst[1:]) < int(src[1:]) and dst not in table:
                    continue
                expected[i, "comb", src, dst] = table.get(dst)
    return expected


def verify_rows(analysis, wires, arcs, composite):
    for row in analysis["routes"]:
        key = row["to"], row["to_pin"]
        expected = wires[key]
        if not composite and "covered_steps" not in analysis["coverage"]:
            row = {"covered": [], **row}
        check(all(row[k] == v for k, v in expected.items()), ("route", row, expected))
    check(Counter((r["to"], r["to_pin"]) for r in analysis["routes"]) == Counter(wires.keys()),
          "duplicate or omitted sink")
    actual = {}
    for arc in analysis["arcs"]:
        key = arc["cell"], arc["kind"], arc["from"], arc["to"]
        check(key not in actual, ("duplicate arc", key))
        actual[key] = arc["delay_ps"]
    check(arcs == actual, ("missing or incorrect cell arcs", list(arcs.items() ^ actual.items())[:5]))


def verify_paths(cells, drivers, wires, arcs, analysis, period):
    def clock(i, pin):
        net = cells[i]["inputs"][clock_pin(cells[i], pin)]
        driver = cells[drivers[net][0]]
        check(driver["kind"] == "clock", ("unbound clock", i, pin))
        return driver["name"]

    def origin(i, pin):
        cell = cells[i]
        if cell["kind"] in STATE:
            return "state", clock(i, pin)
        if cell["kind"] in ("input", "clock"):
            return cell["kind"], cell["name"].split("[")[0]
        check(cell["kind"] == "lut" and not cell["inputs"], ("unexpected launch", cell))
        return "constant", None

    @cache
    def arrivals(net):
        # For each independent launch group retain the worst complete delay
        # and whether any other path to this net lacked timing information.
        i, out = drivers[net]
        cell = cells[i]
        if cell["kind"] in STATE:
            return [(origin(i, out), arcs[i, "tcq", clock_pin(cell, out), out])]
        if not cell["inputs"]:
            delay = 0 if cell["kind"] == "lut" else arcs[i, "comb", "PAD", out]
            return [(origin(i, out), delay)]
        groups = defaultdict(set)
        for pin, previous in cell["inputs"].items():
            key = i, "comb", pin, out
            if key not in arcs:
                continue
            for source, ps in arrivals(previous):
                groups[source].add(add(ps, arcs[key], wires[i, pin]["delay_ps"]))
        result = []
        for source, delays in groups.items():
            if None in delays:
                delays.remove(None)
                result.append((source, None))
            if delays:
                result.append((source, max(delays)))
        return result

    expected = {}
    for (i, pin), wire in wires.items():
        kind = cells[i]["kind"]
        if kind not in STATE and kind != "output":
            continue
        if kind == "output":
            final = arcs[i, "comb", pin, "PAD"]
        elif pin in CLOCKS:
            final = 0
        else:
            final = arcs[i, "setup", pin, clock_pin(cells[i], pin)]
        for group, delay in arrivals(wire["net"]):
            total = add(delay, wire["delay_ps"], final)
            expected[i, pin, group, total is None] = total

    counts, statuses, same_clock = Counter(), Counter(), Counter()
    worst = None
    for path in analysis["paths"]:
        i, pin = path["to"], path["to_pin"]
        chain = [analysis["routes"][n] for n in path["routes"]]
        first, last = chain[0], chain[-1]
        check((last["to"], last["to_pin"], first["from"]) == (i, pin, path["from"]),
              ("wrong endpoints", path))
        j, start = first["from"], first["from_pin"]
        kind, name = origin(j, start)
        launch = name if kind in ("state", "clock") else None
        capture = None if cells[i]["kind"] == "output" else clock(i, pin)
        required = []
        if kind == "state":
            required.append((j, "tcq", clock_pin(cells[j], start), start))
        elif kind != "constant":
            required.append((j, "comb", "PAD", start))
        for left, right in zip(chain, chain[1:]):
            check(left["to"] == right["from"], ("disconnected chain", path))
            required.append((left["to"], "comb", left["to_pin"], right["from_pin"]))
        if cells[i]["kind"] == "output":
            required.append((i, "comb", pin, "PAD"))
        elif pin not in CLOCKS:
            required.append((i, "setup", pin, clock_pin(cells[i], pin)))
        actual = [analysis["arcs"][n] for n in path["arcs"]]
        check([(a["cell"], a["kind"], a["from"], a["to"]) for a in actual] == required,
              ("wrong arc sequence", path))
        total = add(*(step["delay_ps"] for step in chain + actual))
        check(total == path["delay_ps"] == expected.pop((i, pin, (kind, name), total is None)),
              ("non-critical or incorrect path delay", path))

        if kind == "input" and name == "data_a":
            launch = "clk"  # TraceTop: 1.1 ns maximum input delay, rising clk.
        if pin in CLOCKS:
            category = "clock"
        elif kind == "constant":
            category = "constant"
        elif cells[i]["kind"] == "output":
            category = "feedthrough" if kind == "input" else "output"
        elif kind == "input":
            category = "input"
        else:
            category = "same_clock" if launch == capture else "cross_clock"
        capture_rising = not (cells[i]["kind"] == FALL and clock_pin(cells[i], pin) == "WCLK")
        budget = None
        if category in ("same_clock", "input") and launch == capture:
            budget = (period if capture_rising else period // 2) - (1100 if category == "input" else 0)
        slack = budget - total if budget is not None and total is not None else None
        if category in ("clock", "constant", "cross_clock"):
            status = "clock_route" if category == "clock" else category
        elif total is None:
            status = "missing_delay"
        elif slack is None:
            status = "unconstrained"
        else:
            status = "negative_slack" if slack < 0 else "estimated"
        values = dict(launch=launch, capture=capture, launch_rising=True,
                      capture_rising=capture_rising, status=status,
                      budget_ps=None if budget is None else str(budget),
                      slack_ps=None if slack is None else str(slack))
        check(path["class"] == category and all(path[k] == v for k, v in values.items()),
              ("incorrect path class or budget", category, values, path))
        counts[category] += 1
        statuses[status] += 1
        if category == "same_clock":
            same_clock[status] += 1
            if total is not None:
                worst = total if worst is None else max(worst, total)
    check(not expected, ("unreported path", list(expected.items())[:4]))
    return counts, statuses, same_clock, worst


def check_library(part, lib):
    # Hard anchors from the archived source tables, independent of cell extraction.
    setup, tcq, lut = {"hx1k": (470, 541, 449), "hx8k": (470, 541, 449),
                       "up5k": (1232, 1391, 1285), "ccgm1a1": (654, 475, 609)}[part]
    check((lib["dff"]["setup"]["D"], lib["dff"]["tcq"]["Q"],
           lib["lut"]["comb"]["I0"]["O"]) == (setup, tcq, lut), ("cell timing", part))
    if part == "ccgm1a1":
        memory, = lib.keys() & {HOLD, HOLD_HIGH}
        check(len(lib[memory]["setup"]) == 33 and len(lib[memory]["tcq"]) == 10,
              "incomplete RAM setup or clock-to-Q table")
    else:
        ram = lib[FALL] if FALL in lib else lib[OLD]
        check(ram["tcq"]["Q0"] == (1179 if part == "up5k" else 2147), ("RAM clock-to-Q", part))
        if FALL in lib:
            check(set(ram["setup"]) == {"RE", *(f"R{i}" for i in range(8))},
                  "incorrect read timing or unsupported falling-edge setup")
        if part == "up5k":
            check(lib[PRODUCT]["comb"]["B1"]["Q0"] == 2472, "missing physical product arc")


def audit(root, name, seed, device, layout, edges):
    report = read(root / "report.json")
    summary = report["timing_analysis"]
    part, package = device["part"], device["package"]
    check((report["part"], report["package"], report["revision"], report["seed"]) ==
          (part, package, device["revision"], seed), "wrong timing target")
    check(report["timing"] == summary["signoff"] == "not_verified"
          and summary["format"] == "xumi-routed-setup-v1"
          and summary["source"] == device["timing"]["source"]
          and summary["hold"] == summary["clock_skew"] == "not_run"
          and summary["reference"] == "ideal_clock", "unsupported timing claim")
    cells = read(root / "circuit.json")["cells"]
    sites = [device["sites"][index] for index in layout["sites"]]
    drivers = {net: (i, pin) for i, cell in enumerate(cells) for pin, net in cell["outputs"].items()}
    wires = routes(cells, sites, layout, edges, drivers)
    arcs = cell_arcs(cells, device["timing"]["cells"])
    composite = "composite" in device["timing"]
    verify_rows(summary, wires, arcs, composite)
    # Keep these anchor periods independent of the design report. The two
    # clocks on the product fixture have equal periods but unrelated domains.
    period = {"ccgm1a1": 100_000, "hx1k": 40_000, "hx8k": 10_000, "up5k": 50_000}[part]
    ports = {"clk", "probe"} if name == "up5k/workload" else {"clk"}
    actual = {r["port"]: (r["period_ns"], r["rise_ns"], r["fall_ns"])
              for r in report["constraints"]["clocks"]}
    interval = (str(period // 1000), "0", str(period // 2000))
    check(actual == dict.fromkeys(ports, interval), ("incorrect primary timing", name, actual))
    classes, statuses, same_clock, worst = verify_paths(cells, drivers, wires, arcs, summary, period)
    counts = dict(routes=len(wires), missing_routes=sum(w["delay_ps"] is None for w in wires.values()),
                  arcs=len(arcs), missing_arcs=sum(delay is None for delay in arcs.values()),
                  paths=sum(classes.values()), missing_paths=sum(p["delay_ps"] is None for p in summary["paths"]),
                  negative_slack=statuses["negative_slack"], unconstrained=statuses["unconstrained"],
                  classes=dict(classes))
    if composite or "covered_steps" in summary["coverage"]:
        counts["covered_steps"] = sum(len(w["covered"]) for w in wires.values())
    if composite:
        check(worst is not None, ("no complete same-clock path", name, seed))
    check(all(summary["coverage"][k] == v for k, v in counts.items()), ("wrong coverage", counts))
    check(classes["same_clock"] and classes["input"] and classes["output"] and classes["clock"],
          ("no registered, port or clock witness", name, classes))
    kinds = Counter(cell["kind"] for cell in cells)
    if name in ("hx1k/workload", "up5k/workload", "masked_bank"):
        check(kinds[HOLD] + kinds[HOLD_HIGH] + kinds[OLD] + kinds[FALL] == 1, ("expected RAM", name))
    if name == "up5k/workload":
        check(kinds[PRODUCT] == 1 and classes["cross_clock"], "missing DSP or clock crossing")
    missing = Counter(cells[i]["kind"] + "." + arc for (i, arc, _, _), ps in arcs.items() if ps is None)
    return dict(case=name, seed=seed, period_ps=period, coverage=counts, statuses=dict(statuses),
                image_sha256=report["image_sha256"], layout_sha256=report["layout_sha256"],
                switches_sha256=report["data_sha256"]["switches.bin"],
                same_clock_estimated=same_clock["estimated"], same_clock_missing=same_clock["missing_delay"],
                same_clock_negative_slack=same_clock["negative_slack"],
                missing_arcs_by_type=dict(missing), worst_complete_same_clock_ps=worst)


def check_part(data, out, target, names):
    device = read(data / target / "device.json")
    check_library(device["part"], device["timing"]["cells"])
    layouts = {}
    for name in names:
        for seed in (1, 7, 41):
            root = out / name / str(seed)
            if target != "ccgm1a1-fbga324":
                root /= "native"
            layouts[root, name, seed] = read(root / "layout.json")
    edges = selected_switches(data / target / "switches.bin", layouts.values(), device)
    cases = []
    for (root, name, seed), layout in layouts.items():
        try:
            cases.append(audit(root, name, seed, device, layout, edges))
        except Exception as error:
            raise ValueError(f"{name} seed={seed}: {error}") from error
    return dict(source=device["timing"]["source"], cases=cases)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("family", choices=("ice40", "gatemate"))
    parser.add_argument("report", type=new_report)
    args = parser.parse_args()
    if args.family == "ice40":
        targets = {f"{part}-{package}": (f"{part}/counter", f"{part}/workload")
                   for part, package in (("hx1k", "tq144"), ("hx8k", "ct256"), ("up5k", "sg48"))}
    else:
        targets = {"ccgm1a1-fbga324": ("pulse_count", "masked_bank")}
    results = {target: check_part(args.data, args.out, target, cases) for target, cases in targets.items()}
    save_report(args.report, json.dumps(dict(verification="routed_setup_crosscheck",
                                              signoff="not_verified", targets=results), indent=2) + "\n")


if __name__ == "__main__":
    main()
