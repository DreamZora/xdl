"""Cross-check each timing report path against the actual SDF graph, in integer ps."""
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal
from pathlib import Path
import re

from frames import check
from readback import reject

ROOT = Path("/new/td")
PERIOD = 41666
LATE = {"setup", "recovery"}
EARLY = {"hold", "removal"}
EXPECTED = {"setup": 566, "hold": 566, "recovery": 14, "removal": 14}


def ps(number):
    ticks = Decimal(number)*1000
    check(ticks == int(ticks), "sub-ps resolution")
    return int(ticks)


def pair(raw):
    a, b, c = map(int, raw.split(":"))
    check(a <= b == c, "unexpected delay columns")
    return a, c


def sdf(text):
    check('(DESIGN "yadan_blink")' in text and "(TIMESCALE 1ps)" in text, "SDF identity")
    check(not re.search(r"\((?:COND|WIDTH|PERIOD|PORT)\b", text), "additional SDF conditions")
    net, cell, limit = {}, {}, {}
    sequence = text.replace("\\", "").split("\n  (CELL\n")[1:]
    check(len(sequence) == 25, "SDF instance count")
    for body in sequence:
        name, = re.findall(r"\(INSTANCE ([^)]*)\)", body)
        for line in body.splitlines():
            if "(INTERCONNECT " in line:
                src, dst, ticks = re.fullmatch(r"\s*\(INTERCONNECT (\S+) (\S+) \(([\d:]+)\)\)", line).groups()
                edge = src.replace("/", "."), dst.replace("/", ".")
                check(not name and edge not in net, "duplicate wire")
                net[edge] = pair(ticks)
            elif "(IOPATH " in line:
                edge, clk, data, last, ticks = re.fullmatch(
                    r"\s*\(IOPATH (?:(?:\((\w+) (\w+)\))|(\S+)) (\S+) \(([\d:]+)\)\)", line).groups()
                check(edge in (None, "posedge"), "IOPATH edge")
                key = name+"."+(clk or data), name+"."+last
                check(key not in cell, "duplicate cell arc")
                cell[key] = pair(ticks)
            elif "(SETUPHOLD " in line or "(RECREM " in line:
                kind, pin, edge, clk, left, right = re.fullmatch(
                    r"\s*\((SETUPHOLD|RECREM) (\S+) \((\w+) (\w+)\) \(([-\d:]+)\) \(([-\d:]+)\)\)", line).groups()
                check(edge == "posedge", "check edge")
                use = ("setup","hold") if kind == "SETUPHOLD" else ("recovery","removal")
                for label, value in zip(use, [left, right], strict=True):
                    early, late = pair(value)
                    key = name+"."+pin, label
                    check(key not in limit and early == late, "ambiguous check")
                    limit[key] = name+"."+clk, early
    check(len(net) == 129 and len(cell) == 168 and len(limit) == 106, "SDF arc count")
    return net, cell, limit


def walks(net, cell, limits):
    """Enumerate independently of path and endpoint counts in TD's STA view."""
    graph = defaultdict(list)
    for src, dst in net.keys() | cell.keys():
        graph[src].append(dst)
    paths = set()
    for start, q in cell:
        if not start.endswith(".clk"):
            continue
        pending = [(start, q)]
        while pending:
            path = pending.pop()
            end = path[-1]
            for kind in LATE | EARLY:
                if (end,kind) in limits:
                    paths.add((path, kind))
            for dst in graph[end]:
                check(dst not in path, "cycle")
                pending.append((*path,dst))
    return paths


@dataclass(frozen=True)
class PathRow:
    pins: tuple
    kind: str
    corner: str
    uncertainty: int
    correction: int
    launch: int
    capture: int
    clock: str
    delays: tuple
    clock_segments: tuple
    check_ps: int
    slack: int

    @property
    def key(self):
        return self.pins, self.kind


ROW = re.compile(r"^(.{20})(.{18})\s*(-?\d+\.\d+)\s+([rf]?)\s*(-?\d+\.\d+)\s*(.*)$")
HEADING = re.compile(r"^([A-Za-z ]+?)\s*:\s+(.*)$", re.M)
END = re.compile(r"^(\S+) \(rising edge triggered by clock clk  \{ rise@0\.000000ns  "
                 r"fall@20\.833000ns  period=41\.666000 \}\)$")


def parse_row(block):
    fields = dict(HEADING.findall("Slack :"+block.split("Delay Type")[0]))
    kind = fields["Check Type"]
    check(kind in LATE | EARLY, "check type")
    late = kind in LATE
    begin = END.fullmatch(fields["Begin Point"])
    end = END.fullmatch(fields["End Point"])
    check(begin and end, "timing edge")
    check(ps(fields["Budget"].split("ns")[0]) == (PERIOD if late else 0), "period")
    peak = ps(fields["Data Path Delay"].split("ns")[0])
    uncertainty = ps(fields["Clock Uncertainty"].split("ns")[0])
    slack = ps(fields["Slack"].removesuffix("ns"))
    launch = arrival = capture = margin = correction = required = None
    pins, delays, segments = [], [], []
    # The two halves start at separate clock source latencies.
    subtotal = 0
    clock_pin = None
    for line in block.split("Delay Type")[1].splitlines()[2:]:
        if not line.strip() or line.startswith("-"):
            continue
        if line.startswith(" "):
            check(line.strip().startswith("pin: "), "net destination")
            pin = line.strip()[5:]
            if launch is None or arrival is not None:
                clock_pin = pin
            else:
                pins.append(pin)
            continue
        label = line[:20].strip()
        if label in ("Arrival", "Required", "Slack"):
            total = ps(line.split()[1])
            if label == "Arrival":
                check(subtotal == total and total-launch == peak, "arrival")
                arrival, subtotal = total, 0
            elif label == "Required":
                check(subtotal == total, "required")
                required = total
            else:
                check(total == slack == (required-arrival if late else arrival-required), "slack")
                break
            continue
        step = ROW.fullmatch(line)
        check(step, "path row")
        delay, sense, running, extra = step.groups()[2:]
        inc = ps(delay)
        subtotal += inc
        check(subtotal == ps(running), "path sum")
        if label in ("PAD", "net (fo=15)"):
            segments.append(inc)
        if label == "launch edge":
            check(inc == 0 and sense == "r" and begin[1] == clock_pin, "launch clock")
            launch = subtotal
            pins.append(clock_pin)
        elif label == "capture edge":
            check(inc == (PERIOD if late else 0) and sense == "r", "capture clock")
            capture = subtotal-inc
        elif launch is not None and arrival is None:
            delays.append(inc)
            if "pin: " in extra:
                pins.append(extra.split("pin: ")[1])
        elif label == kind:
            margin = inc
        elif label == "clock uncertainty":
            check(inc == (-uncertainty if late else uncertainty), "uncertainty")
        elif label == "clock pessimism":
            correction = inc
    else:
        raise ValueError("incomplete timing path")
    check(pins[-1] == end[1] and len(delays) == len(pins), "data pins")
    check(abs(capture-launch+correction) == ps(fields["Clock Skew"].removesuffix("ns")), "skew")
    return PathRow(tuple(pins),kind,fields["Process"],uncertainty,correction,launch,capture,
                   clock_pin, tuple(delays), tuple(segments), margin, slack)


def rows(name, corner, enabled=True):
    text = (ROOT/(name+".rpt")).read_text()
    check("CRPR Enabled        : "+("Yes" if enabled else "No") in text, "CRPR state")
    items = [parse_row(block) for block in re.split(r"^Slack\s*:", text, flags=re.M)[1:]]
    check(all(p.corner == (corner or ("slow" if p.kind in LATE else "fast")) for p in items),
          "wrong process")
    check(enabled or not any(p.correction for p in items), "CRPR disabled")
    for prefix, kinds in [("S", LATE), ("H", EARLY)]:
        wns, = re.findall(prefix+r"WNS:\s*(-?[\d.]+)ns", text)
        check(min(p.slack for p in items if p.kind in kinds) == ps(wns), "summary mismatch")
    return items


def wire_graph(net):
    pins = {}
    text = (ROOT/"design.pnl").read_text()
    for block in text.split("\n\tnet ")[1:]:
        name = block.splitlines()[0].strip()
        for inst, pin in re.findall(r"^\s*([^,\s]+), ([^,\s]+), \[\d+,\d+\] ;$", block, re.M):
            terminal = inst+"."+pin
            check(terminal not in pins, "duplicate terminal")
            pins[terminal] = name
    outside = {("clk","clk_syn_2.ipad"), ("key_n","key_n_syn_2.ipad"), ("led_syn_4.opad","led")}
    check(outside <= net.keys() and all(net[e] == (0,0) for e in outside), "port wiring")
    for edge in net.keys()-outside:
        src, dst = edge
        check(pins[src] == pins[dst] != "_al_n0", "crossed net")
        check(src.rsplit(".",1)[1].startswith(("q[","f[","fx[","fco","di")), "wire direction")
    check(set(p for e in net.keys()-outside for p in e) ==
          {p for p,n in pins.items() if n != "_al_n0"}, "omitted active port")


def insert(net, cell, pin, column):
    return cell["clk_syn_2.ipad","clk_syn_2.di"][column], net["clk_syn_2.di",pin][column]


def physical(data, pins, kind):
    """Recompute a whole path from the original delay file, without the printed budget adjustments."""
    net, cell, limits = data
    late = kind in LATE
    col = int(late)
    edges = zip(pins, pins[1:])
    delays = []
    for i, edge in enumerate(edges):
        model = cell if i % 2 == 0 else net
        check(edge in model, "missing arc")
        delays.append(model[edge][col])
    clock, limit = limits[pins[-1], kind]
    launch = insert(net, cell, pins[0], col)
    capture = insert(net, cell, clock, 1-col)
    span = sum(launch)-sum(capture)+sum(delays)
    slack = PERIOD-span-limit if late else span-limit
    return clock, limit, tuple(delays), (*launch,*capture), slack


def compare(data, row):
    clock, limit, delays, segments, slack = physical(data, row.pins, row.kind)
    late = row.kind in LATE
    sign = 1 if late else -1
    check(row.clock == clock, "capture clock")
    check(row.delays[:-1] == delays, "data propagation")
    # SDF folds the final local LUT/register delay into the setup/hold pair.
    check(sign*(row.delays[-1]-row.check_ps) == limit, "effective limit")
    gaps = tuple(a-b for a,b in zip(segments, row.clock_segments, strict=True))
    check(all(value >= 0 for value in gaps), "clock envelope")
    width = sum(gaps)
    check(row.uncertainty in (0,100) and sign*row.correction >= 0, "clock allowance")
    check(slack + width - row.uncertainty + sign*row.correction == row.slack, "adjusted slack")
    return slack, gaps


def scope(items, paths):
    check(Counter(row.kind for row in items) == EXPECTED, "check inventory")
    check(len(items) == len(paths) and {row.key for row in items} == paths, "path inventory")


def bounds(items):
    return {kind:min(row.slack for row in items if row.kind == kind)
            for kind in EXPECTED}


def spread(values):
    values = list(values)
    return [min(values), max(values)]


def summarize(items, data):
    net, cell, limits = data
    wire_graph(net)
    expected = walks(net, cell, limits)
    scope(items, expected)
    gaps = Counter()
    raw = {}
    for row in items:
        slack, offsets = compare(data, row)
        gaps[offsets] += 1
        raw[row.kind] = min(slack, raw.get(row.kind, slack))
    cols = {"clock_pad": [cell["clk_syn_2.ipad","clk_syn_2.di"]],
            "clock_net": [v for (src, _),v in net.items() if src=="clk_syn_2.di"],
            "key_pad": [cell["key_n_syn_2.ipad","key_n_syn_2.di"]],
            "key_net": [v for (src, _),v in net.items() if src=="key_n_syn_2.di"],
            "output_tcq": [cell["led_syn_4.osclk","led_syn_4.opad"]],
            "output_net": [net["led_syn_4.opad","led"]]}
    clocks = {k: dict(paths=len(v), min_ps=spread(pair[0] for pair in v),
                      max_ps=spread(pair[1] for pair in v)) for k,v in cols.items()}
    return dict(sdf=dict(nets=len(net), arcs=len(cell), constraints=len(limits),
                         explicit_zero_links=sum(v == (0,0) for v in net.values()), ranges=clocks),
                paths=Counter(row.kind for row in items),
                physical_endpoints={kind:len({row.pins[-1] for row in items if row.kind==kind})
                                    for kind in EXPECTED},
                clock_segments_minus_sta_ps=[dict(deltas=pair, paths=n) for pair,n in sorted(gaps.items())],
                propagated_segments=sum(len(row.pins)-1 for row in items),
                sdf_envelope_slack_ps=raw, reported_slack_ps=bounds(items),
                uncertainty_ps=Counter(row.uncertainty for row in items),
                common_path_ps=Counter(abs(row.correction) for row in items))


def compare_summary(single, many):
    def targets(items):
        return {(r.clock, r.kind, r.pins[-1]) for r in items}

    check(len(single) == 82 and len(targets(single)) == 82, "endpoint count")
    check(set(single) <= set(many) and bounds(single) == bounds(many), "endpoint extremes")
    return Counter(row.kind for row in single)


def failures(text, data, items):
    sample = min(items, key=lambda r:r.slack if r.kind == "setup" else PERIOD*2)
    net, cell, limit = data
    edge = next(iter(zip(sample.pins[1:], sample.pins[2:])))
    wire = net.copy()
    del wire[edge]
    bad = net.copy()
    bad[edge] = tuple(v+1 for v in net[edge])
    reversed_clock = cell.copy()
    key = "clk_syn_2.ipad", "clk_syn_2.di"
    reversed_clock[key] = tuple(reversed(cell[key]))
    faults = [
        reject("SDF arc count", sdf, re.sub(r"^.*\(INTERCONNECT clk_syn_2/di .*$", "", text, count=1, flags=re.M)),
        reject("IOPATH edge", sdf, text.replace("(posedge clk)", "(negedge clk)", 1)),
        reject("missing arc", compare, (wire, cell, limit), sample),
        reject("data propagation", compare, (bad, cell, limit), sample),
        reject("clock envelope", compare, (net, reversed_clock, limit), sample),
        reject("adjusted slack", compare, data, replace(sample, correction=0)),
        reject("check inventory", scope, items[1:], walks(*data)),
    ]
    compare(data, sample)
    return faults


def audit(result):
    reports = {}
    files = {name:(ROOT/(name+".sdf")).read_text() for name in ("slow", "fast", "combined")}
    models = {name:sdf(text) for name,text in files.items()}
    check(models["combined"] == models["slow"] != models["fast"], "combined SDF selection")
    result["study"] = {}
    for name in ("slow", "fast", "combined"):
        label = name.upper() if name != "combined" else "SLOW_FAST"
        corner = name if name != "combined" else None
        small = rows(label+"-1024", corner)
        large = rows(label+"-2048", corner)
        check(Counter(small) == Counter(large), "unstable path set")
        reports[name] = large
        entry = result["study"][name] = {}
        if corner:
            entry.update(summarize(large, models[name]))
        else:
            expected = [p for other in ("slow","fast") for p in reports[other]
                        if (p.kind in LATE) == (other=="slow")]
            check(Counter(expected) == Counter(large), "cross-corner path selection")
            entry["reported_slack_ps"] = bounds(large)
        entry["per_endpoint"] = compare_summary(rows(label, corner), large)
    combined = rows("endpoints", None)
    check(Counter(combined)==Counter(rows("SLOW_FAST",None))==Counter(rows("restored",None)), "restored paths")
    disabled = rows("disabled", None, enabled=False)
    old = {(r.clock, r.kind, r.pins[-1]):r for r in combined}
    check(len(old) == len(disabled) == 82, "changed endpoint counts")
    matched = 0
    for item in disabled:
        prior = old.pop((item.clock,item.kind,item.pins[-1]))
        if prior.key == item.key:
            matched += 1
            check(item == replace(prior, correction=0, slack=prior.slack-abs(prior.correction)),
                  "clock correction removal")
    check(matched and not old, "endpoint coverage")
    result["crpr"] = dict(same_path=matched, changed_path=len(disabled)-matched,
                          disabled_slack_ps=bounds(disabled), restored=True)
    capped = rows("detailed",None)
    check(set(capped)<=set(reports["combined"]), "different truncated path")
    result["capped"] = Counter(row.kind for row in capped)
    result["faults"] = failures(files["slow"], models["slow"], reports["slow"])
    result["faults"].append(reject("data propagation", compare, models["fast"], reports["slow"][0]))
