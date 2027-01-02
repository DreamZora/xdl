"""Insert only measured selectors, then read them from transmitted frames."""
from copy import deepcopy
import json
from pathlib import Path
import tomllib

import circuit
import edit
from fanout import flip
import feedback
from frames import check, parse
from model import STAGES, toml
from pins import at, changes
from projection import frames
from readback import reject
from variants import BASIC, RIPPLE, body

# Owner within the existing observed graph, not a naming convention of the part.
LOGIC = {"x2y1z2": ("invert",), "x2y2z2": ("middle", "clear10"),
         "x2y2z3": ("bottom", "terminal"), "x2y3z2": ("upper", "eighteen")}


def expand(locate, controls):
    groups = {}
    occupied = set()

    def add(owner, site, attrs):
        base = locate(site[:-1]+"0")[0]
        pairs = []
        for key, expected in attrs.items():
            code = controls[site[-1]][key][expected]
            check(code, "empty control")
            for offset, value in code:
                check(base+offset not in occupied, "selector overlap")
                occupied.add(base+offset)
                pairs.append([base+offset, value])
        groups[owner] = pairs

    for i, site in enumerate(STAGES):
        add(f"segment{i}", site, RIPPLE)
    for site, owners in LOGIC.items():
        for lane, owner in enumerate(owners):
            attrs = {f"LSFMUX{lane}":"FUNC5"}
            if lane == 0:
                attrs["MODE"] = "LOGIC"
            add(owner, site, attrs)
    return groups, occupied


def positions(graph):
    fixed = {w["bit"] for obj in graph["sites"]+graph["switches"] for w in obj.get("writes", [])}
    mode = graph["modes"]["ten"]
    rows = set(mode.get("declaration", mode)["nodes"][0]["offsets"])
    check(fixed.isdisjoint(rows) and len(rows) == 16, "comparison field")
    return fixed | rows


def model(summary, locate, fields):
    verified = json.loads(Path("/verified.json").read_bytes())
    check(verified["valid"] and all(case["force"]["wrong"] == case["force"]["extra"] ==
          case["force"]["missed"] == 0 for case in verified["ripple_forces_E"].values()),
          "unverified controls")
    graph = tomllib.loads(Path("/part/device.toml").read_text())
    extras, used = expand(locate, fields)
    before = positions(graph)
    check(len(before) == 2927 and before.isdisjoint(used), "existing field overlap")
    sites = {site["name"]:site for site in graph["sites"]}
    for owner, group in extras.items():
        sites[owner]["writes"].extend(dict(bit=p, value=bool(value)) for p, value in group)
    check(positions(graph) == before | used, "lost selector")
    graph["revision"] = "joined-modes-1"

    def store(name):
        with Path("/out", name).open("x") as stream:
            for key, value in graph.items():
                print(key+"="+toml(value), file=stream)

    with Path("/out/extra.json").open("x") as stream:
        json.dump(extras, stream)
    for label in ("base", "all", "restore"):
        with Path("/out", label+".json").open("xb") as dst:
            dst.write(Path("/part", label+".json").read_bytes())
    store("device.toml")
    bit, value = extras["segment0"][0]
    sites["P23"]["writes"].append(dict(bit=bit, value=not value))
    store("conflict.toml")
    adder = sum(len(group) for name, group in extras.items() if name.startswith("segment"))
    summary.update(previous=len(before), added=len(used), ripple=adder, logic=len(used)-adder,
                   overlap=len(before & used), total=len(used | before), owners=len(extras))


def read_modes(locate, fields, cells, image):
    group = {}
    ambiguous = 0
    for cell in cells.values():
        if cell.model != "lslice":
            continue
        x, y, z = cell.xyz
        tile = f"x{x}y{y}z"
        physical = tile+str(z)
        origin = locate(tile+"0")[0]
        if physical in STAGES:
            required = RIPPLE
        else:
            check(physical in LOGIC, "unexpected logic slice")
            required = dict(MODE="LOGIC")
            required.update({f"LSFMUX{i}":"FUNC5" for i in range(len(LOGIC[physical]))})
        declared = {k:v for k, v in cell.attrs.items() if k in BASIC}
        check(declared == required, "missing or wrong selection")
        for key, expected in declared.items():
            options = fields[str(z)][key]
            compatible = {label for label, code in options.items() if code and
                          all(at(image, origin+offset) == v for offset, v in code)}
            allowed = {"LUTF", "SUM"} if expected == "SUM" and key.startswith("LSFMUX") else {expected}
            check(compatible == allowed, "wrong mode or output code")
            ambiguous += int(len(compatible) > 1)
            for delta, value in options[expected]:
                address = origin+delta
                check(address not in group, "repeated selection")
                group[address] = value
    check(ambiguous == 12, "carry F ambiguity")
    return group


def verify_owners(placed, previous, extra):
    check(placed.keys() == previous.keys(), "placement changed")
    for name, (cell, site) in placed.items():
        old, prior = previous[name]
        check(cell == old and site["pins"] == prior["pins"] and site["mode"] == prior["mode"] and
              (site["x"], site["y"]) == (prior["x"], prior["y"]), "site changed")
        target = prior["writes"]+[dict(bit=p, value=bool(v)) for p, v in extra.get(name, [])]
        check(site["writes"] == target, "wrong site or selector address")


def faults(locate, fields, cells, raw, placed, old, extra):
    missing = deepcopy(cells)
    del feedback.chain(missing)[1].attrs["LSFXMUX0"]
    errors = [reject("missing or wrong selection", read_modes, locate, fields, missing, frames(raw))]
    moved = deepcopy(placed)
    a = moved["segment2"][1]["writes"]
    b = moved["segment3"][1]["writes"]
    a[-1], b[-1] = b[-1], a[-1]
    errors.append(reject("wrong site or selector address", verify_owners, moved, old, extra))
    # LUT rows and the full carry signature stay unchanged in each mutation.
    check(feedback.chain(cells)[0].xyz == (3, 1, 2), "carry origin")
    origin = locate("x3y1z0")[0]
    for key in RIPPLE:
        offset, _ = fields["2"][key][RIPPLE[key]][0]
        address = origin+offset
        bad = flip(raw, address)
        check(address not in circuit.locations(cells.values()), "truth row edited")
        errors.append(reject("wrong mode or output code", read_modes, locate, fields, cells, bad))
    return errors


def audit(summary, locate, fields):
    lut = json.loads(Path("/fields.json").read_bytes())
    hand, _, _ = feedback.read("hand", locate, lut)
    pattern = [c.tables for c in feedback.chain(hand)]
    extra, used = expand(locate, fields)
    expected = {p:v for entries in extra.values() for p, v in entries}
    cases = json.loads(Path("/cases.json").read_bytes())
    status = json.loads(Path("/production/status.json").read_bytes())
    check(status == dict(dict.fromkeys(cases, "native"), conflict="E_IMPLEMENT"), "delivery incomplete")
    summary.update(revision=Path("/production/revision.txt").read_text().strip(), board="not_run",
                   timing="not_verified", cases={}, conflict=status["conflict"])
    for name, (key, init, clock, count) in cases.items():
        current = Path("/production", name, "delivery")
        previous = Path("/previous", name, "delivery")
        placed, raw, report = circuit.read(current)
        old, original, ref = circuit.read(previous)
        verify_owners(placed, old, extra)
        check(json.loads((current/"layout.json").read_bytes()) == json.loads((previous/"layout.json").read_bytes()),
              "routing changed")
        before = positions(ref["device_bindings"])
        after = positions(report["device_bindings"])
        check(len(before) == 2927 and before.isdisjoint(used) and after == before | used, "scope changed")
        image = frames(raw)
        changed = changes(image, frames(original))
        check(changed == {p for p, v in expected.items() if v}, "unrelated change")
        root = Path("/vendor", name)
        check(json.loads((root/"sample.json").read_bytes())["steps"][0]["exit_code"] == 0, "TD status")
        text = (root/"td/check.pnl").read_text()
        check(body(text) == Path("/requests", name+".pnl").read_text(), "TD placement changed")
        target = parse((root/"td/design.bit").read_bytes(), "yadan_blink")
        cells, coverage = feedback.project(text, image, locate, lut)
        check(coverage["bits"] == 816 and circuit.locations(cells.values()) <= before, "missing table")
        check(read_modes(locate, fields, cells, image) == read_modes(locate, fields, cells, target)
              == expected, "different declarations")
        check(all(at(image, p) == at(target, p) for p in after), "TD mismatch")
        check(sum(int.from_bytes(row, "big").bit_count() for row in image) == sum(at(image, p) for p in after),
              "unexpected bit outside projection")
        terminal = edit.INTERVAL[key]-1
        edit.check_row(image, locate("x3y2z1"), key)
        circuit.full(placed, feedback.chain(cells), init, terminal)
        for lamp in (0, 1):
            check(not feedback.replay(cells, "count", "xumi$sys$release", pattern, lamp, terminal, init),
                  "wrong feedback")
        if name == "base":
            first, baseline, control = raw, image, target
            identity = report["data_sha256"]
            summary["rejected"] = faults(locate, fields, cells, raw, placed, old, extra)
        check(report["data_sha256"] == identity, "changed package")
        delta = changes(image, baseline)
        check(delta == changes(target, control) and len(delta) == count, "payload difference")
        if name == "restore":
            check(first == raw, "restore failed")
        summary["cases"][name] = dict(absolute=len(after), added=len(used), newly_set=len(changed), wrong=0,
                                     changed=len(delta), frames=len(image), clock=clock, init=init, key=key,
                                     tables=coverage["tables"], ambiguous_F=12, states=2*feedback.STATES)
    summary["restored"] = True
