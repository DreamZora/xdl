"""Join configuration owners before delivery; independently rederive routed paths afterwards."""
from pathlib import Path
import json
import sys
import tomllib

from frames import check, parse
from pins import at, changes
from projection import frames
from readback import reject

CASES = json.loads(Path("/cases.json").read_bytes())
SCOPE = {"pilot": (57, 130, 1307, 40), "expanded": (73, 185, 1947, 47)}


def part(path):
    return tomllib.loads(Path(path).read_text())


def positions(table):
    return {w["bit"] for s in table["sites"] + table["switches"] for w in s.get("writes", [])}


def join(output):
    from model import toml
    editable = part("/programmable.toml")
    pads = part("/pads.toml")
    sources = part("/sources.toml")

    def sites(table):
        return {s["name"]: s for s in table["sites"]}

    def store(folder, name, data):
        with (folder/name).open("x") as stream:
            for key, item in data.items():
                print(key+"="+toml(item), file=stream)

    common = positions(pads) & positions(sources)
    check(len(common) == 936 and len(positions(pads)-common) == 18 and
          len(positions(sources)-common) == 26, "control groups overlap")
    mode = editable["modes"]["ten"]
    rows = set(mode["nodes"][0]["offsets"])
    check(len(rows) == 16 and positions(editable) == common - rows, "comparison field")
    for label, (_, _, size, _) in SCOPE.items():
        graph = part("/"+label+".toml")
        check(common <= positions(graph) and len(positions(graph)-common) == size, "ordinary route fields")
        path = positions(graph)-common
        check(path.isdisjoint(positions(pads) | positions(sources)), "path overlaps a control")
        placed = sites(graph)
        for owner in (pads, sources):
            for name, site in sites(owner).items():
                target = placed[name]
                check(site["mode"] == target["mode"] and site["resources"] == target["resources"],
                      "placement identity")
                extras = [w for w in site["writes"] if w["bit"] not in common]
                target["writes"].extend(extras)
        compare = placed["ten"]
        check({w["bit"] for w in compare.pop("writes")} == rows, "wrong gate")
        compare["base"] = 0
        graph["modes"]["ten"] = mode
        graph["requires"].append("logic")
        graph["revision"] = "joined-"+label+"-1"
        total = len(positions(graph) | rows)
        check(total == 980+size and positions(graph).isdisjoint(rows), "coverage")
        folder = Path("/out", label)
        folder.mkdir()
        for board in ("base", "all", "restore", "open"):
            source = label if board == "open" else board
            with (folder/(board+".json")).open("xb") as dst:
                dst.write(Path("/"+source+".json").read_bytes())
        store(folder, "device.toml", graph)
        # A new pad requirement cannot contradict the programmed register input.
        selector = next(w for w in placed["x3y2z0q1_clear"]["writes"] if w["bit"] not in common)
        placed["P23"]["writes"].append(dict(bit=selector["bit"], value=not selector["value"]))
        store(folder, "conflict.toml", graph)
        output[label] = dict(total=total, rows=len(rows), route=size, sources=26, pads=18)


def controls(output):
    from edit import equation
    status = json.loads(Path("/status.json").read_bytes())
    check(status.keys() == SCOPE.keys() and all(
        rows == dict(dict.fromkeys(CASES, "delivered"), conflict="E_IMPLEMENT", open="E_IMPLEMENT")
        for rows in status.values()), "missing native result")
    def body(label):
        text = Path("/"+label+".pnl").read_text()
        return text[text.index("Pnl Version:"):]

    base = body("base")
    reset = body("both")
    edits = []
    for i, (before, after) in enumerate(zip(base.splitlines(), reset.splitlines(), strict=True)):
        if before != after:
            check("REG1_REGSET:RESET" in before and before.replace("RESET", "SET") == after, "reset mismatch")
            edits.append(i)
    check(len(edits) == 2, "missing reset")
    for name, (key, init, clock, _) in CASES.items():
        text = body("all" if clock == "all" else "base")
        check(text.split("\n\tnet ")[0] == base.split("\n\tnet ")[0], "modified placement")
        lines = text.splitlines(keepends=True)
        if init:
            for i in edits:
                check("REG1_REGSET:RESET" in lines[i], "moved register")
                lines[i] = lines[i].replace("RESET", "SET")
        with Path("/out", name+".pnl").open("x") as stream:
            stream.write(equation("".join(lines), key))
        with Path("/out", name+".adc").open("xb") as stream:
            stream.write(Path("/pins.adc").read_bytes())
    output.update(cases=len(CASES), reset_positions=len(edits))


def audit(output):
    import edit
    import feedback
    import gaps
    import logic
    import paths
    import routes

    profiles, locate = gaps.install()
    previous = part("/before/device.toml")
    text = Path("/divider.pnl").read_text()
    field_map = json.loads(Path("/fields.json").read_bytes())
    established = positions(previous)
    check(len(established) == 936, "prior scope")
    sources = part("/sources.toml")
    lookup = {w["bit"]: int(w["value"]) for site in sources["sites"] for w in site["writes"]
              if w["bit"] not in established}
    pads = json.loads(Path("/pad-fields.json").read_bytes())
    levels = {p:level for group in pads.values() for p, level in group}
    check(len(lookup) == 26 and len(levels) == 18 and
          len(established | lookup.keys() | levels.keys()) == 980, "field collision")
    original = frames(Path("/first/image.bit").read_bytes())
    hand, _, _ = feedback.read("hand", locate, field_map)
    signature = [c.tables for c in feedback.chain(hand)]
    output.update(revision=Path("/production/revision.txt").read_text().strip(), board="not_run",
                  timing="not_verified", cases={})
    for label, (receivers, count, size, nets) in SCOPE.items():
        plan, _ = paths.analyze(previous, text, profiles, locate, label == "expanded")
        if label == "pilot":
            pilot = plan
        else:
            plan, _ = paths.extend(previous, text, profiles, locate, plan)
            check(pilot["paths"].items() <= plan["paths"].items(), "lost existing route")
        check(len(plan["paths"]) == receivers, "terminal count")
        series = output["cases"][label] = {}
        for name, (key, init, clock, changes_count) in CASES.items():
            root = Path("/production", label, name, "delivery")
            transfer = (root/"image.bit").read_bytes()
            image = frames(transfer)
            vd = Path("/vendor", name)
            check(json.loads((vd/"sample.json").read_bytes())["steps"][0]["exit_code"] == 0 and
                  all(word not in (vd/"td.log").read_text(errors="replace").lower()
                      for word in ("error:", "warning:")), "TD status")
            actual = parse((vd/"td/design.bit").read_bytes(), "yadan_blink")
            design = (vd/"td/check.pnl").read_text()
            check(design[design.index("Pnl Version:"):] == Path("/reference", name+".pnl").read_text(),
                  "changed placement")
            selected, data = routes.decode(plan, image, profiles, locate)
            check(routes.decode(plan, actual, profiles, locate) == (selected, data), "routing")
            check(len(selected) == count and len(data) == size, "route scope")
            points = established | lookup.keys() | levels.keys() | data.keys()
            check(len(points) == size+980, "projection alias")
            check(all(at(image, p) == level for p, level in (lookup | levels).items()),
                  "pad or register source changed")
            check(all(at(image, p) == at(actual, p) for p in points), "TD mismatch")
            check(sum(int.from_bytes(row, "big").bit_count() for row in image) == sum(at(image,p) for p in points),
                  "write outside window")
            edit.check_row(image, locate("x3y2z1"), key)
            cells, _ = feedback.project(design, image, locate, field_map)
            terminal = edit.INTERVAL[key]-1
            for lamp in (0, 1):
                check(not feedback.replay(cells, "count", "xumi$sys$release", signature, lamp, terminal, init),
                      "image state")
            pairs, _, report = logic.read(root)
            check(routes.actual(root, report, pairs, plan, selected) == nets, "net count")
            logic.full(pairs, feedback.chain(cells), init, terminal)
            if name == "base":
                first, baseline, vendor = transfer, image, actual
                check(changes(image, original) == {p for p, v in (data | levels | lookup).items() if v},
                      "baseline change")
                identity = report["data_sha256"]
                errors = routes.faults(plan, transfer, profiles, locate)
                errors.append(reject("wrong comparison row", edit.check_row, image, locate("x3y2z1"), 1))
                series["faults"] = errors
            check(report["data_sha256"] == identity, "package changed")
            delta = changes(image, baseline)
            check(delta == changes(actual, vendor) and len(delta) == changes_count, "payload difference")
            if name == "restore":
                check(first == transfer, "restoration")
            series[name] = dict(absolute=len(points), wrong=0, changed=len(delta), init=init, key=key,
                                receivers=receivers, nets=nets, steps=count, route_bits=len(data),
                                states=2*feedback.STATES, mapping=report["mapping"], clock=clock)


if __name__ == "__main__":
    report = {}
    try:
        if sys.argv[1] == "join":
            join(report)
        elif sys.argv[1] == "controls":
            controls(report)
        else:
            audit(report)
    finally:
        print(json.dumps(report, indent=2))
