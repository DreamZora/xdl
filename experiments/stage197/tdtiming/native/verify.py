"""Independent arithmetic on the original SDF, not the projected timing tables."""
from pathlib import Path
import json

from frames import check
from measuring import FRONT, BACK, PERIOD, samples
from paths import sdf, walks, physical, EXPECTED
from collections import Counter
import re


def expected_data(placed, name):
    original = sdf(Path("/"+name+".sdf").read_text())
    paths = walks(*original)
    check(Counter(kind for _,kind in paths) == EXPECTED, "SDF workload")
    at = {place: signal for signal,place in placed.items()}
    launchers = {f"{cell}.q[{lane}]":signal for (cell,lane), signal in at.items()}
    results = {}
    for pins, kind in paths:
        if kind not in ("setup","hold"):
            continue
        cell, pin = pins[-1].rsplit(".", 1)
        if cell == placed["pad"][0]:
            check(pin in ("ce","do[0]"), "output register capture")
            dest, role = "pad", "EN" if pin == "ce" else "D"
        else:
            lane = re.fullmatch(r"(?:mi|c|d)\[([01])\]", pin)
            check(lane, "unbound input")
            dest, role = at[cell,lane[1]], "D"
        slack = physical(original, pins, kind)[-1]
        key = dest, role, kind
        expected = results.setdefault(key, {})
        driver = launchers[pins[1]]
        expected[driver] = min(slack, expected.get(driver, slack))
    check(len(results) == 54, "register checks")
    return results


def data_replay(case, name, placed, rows, cells):
    expected = expected_data(placed, name)
    faults = {("no_inverter","slow"): {("pad","D","setup"), ("pad","D","hold")},
              ("no_early","fast"): {("pad","EN","hold")}}
    missing = faults.get((case,name), set())
    extrema = {}
    for key, drivers in sorted(expected.items()):
        dest, role, kind = key
        row = rows[key]
        if key in missing:
            check(row["slack_ps"] is None and row["missing"], "masked missing arc "+str(key))
            continue
        minimum = min(drivers.values())
        check(row["missing"] is None and row["slack_ps"] == str(minimum),
              f"{case} {name} {dest} {role} {kind} expected {minimum}, got {row['slack_ps']} ({row['missing']})")
        signal = cells[row["path"]["from"]]["name"]
        check(drivers.get(signal) == minimum and cells[row["path"]["to"]]["name"] == dest, "path identity")
        extrema[kind] = min(minimum, extrema.get(kind,minimum))
    return dict(known=len(expected)-len(missing), missing=len(missing), worst_ps=extrema)


def verify(case, measurements, physical_cells):
    board = case == "board"
    data_paths = board or case in ("complete_paths", "no_inverter", "no_early", "no_carry")
    full = case in ("divider", "gap") or data_paths
    folder = Path("/native", case, "delivery")
    report = json.loads((folder/"report.json").read_text())
    check(report["board"] == "not_run" and report["timing"] == "not_verified", "boundary")
    timing = report["timing_analysis"]["scenarios"]
    check(timing["status"] == "incomplete" and timing["corners"].keys() == measurements.keys(),
          "incomplete timing")
    cells = json.loads((folder/"circuit.json").read_text())["cells"]
    layout = json.loads((folder/"layout.json").read_text())
    sites = report["device_bindings"]["sites"]
    placed = {sites[s]["name"]: cell for s, cell in zip(layout["sites"], cells, strict=True)}
    if board:
        check(len(placed) == len(sites) == len(cells) == 56, "unexpected three-port size")
        check({s["name"]:s["pad"] for s in sites if s["pad"]} ==
              {"clk":"34","key_n":"50","led":"23"}, "package pins")
        check(all(placed[pin]["name"] == pin for pin in ("clk","key_n","led")), "pad identity")
    front, back = (FRONT, BACK) if full else ("front", "back")
    check(placed["stage" if full else "a"]["name"] == front and
          placed["release" if full else "b"]["name"] == back, "flop assignment")
    wires = {c["name"]: c for c in cells}
    check(wires[front]["kind"] == wires[back]["kind"] == "adff_low_1" and
          wires[front]["outputs"]["Q"] == wires[back]["inputs"]["D"] and
          all(wires[s]["inputs"]["ARST"] == wires["key_n"]["outputs"]["O"] for s in (front,back)),
          "asynchronous chain")
    check((folder/"image.bit").read_bytes() == (b"\x08\x00" if full else b"\x07"), "connection witness")
    result = {}
    for name, data in measurements.items():
        table = timing["corners"][name]
        # A separate missing branch is a second witness, not a duplicate
        # or a replacement for the worst fully measured path at that pin.
        carry_gap = case == "no_carry" and name == "slow"
        rows, extra = {}, {}
        for r in table["checks"]:
            key = r["endpoint"], r["pin"], r["check"]
            if carry_gap and key[:2] == ("count[22]", "D") and r["missing"]:
                check(key not in extra and r["slack_ps"] is None and "CI->Q3" in r["missing"],
                      "missing carry branch")
                extra[key] = r
            else:
                check(key not in rows, "unexpected duplicate")
                rows[key] = r
        total = 164 if board else 210 if full else 12
        check(table["missing"] > 0 and len(rows) == total, "timing rows")
        if carry_gap:
            check({k[2] for k in extra} == {"setup","hold"}, "omitted carry witness")
        checks = {}
        registers = data["registers"]

        def insertion(signal, column):
            return data["clock_pad"][column]+registers[signal]["clock"][column]

        def path(src, target, pin, arc, interconnect, limit, fault=None):
            early = arc in ("hold", "removal")
            launch = FRONT if src == front else BACK
            receiver = BACK if target == back else target
            index = 0 if early else 2
            delay = registers[launch]["tcq"][index]+interconnect[index]
            start, end = insertion(launch, index), insertion(receiver, 2-index)
            want = (start+delay-end-limit) if early else (PERIOD+end-start-delay-limit)
            row = rows[target, pin, arc]
            details = row["path"]
            check(row["launch_rising"] and row["capture_rising"] and
                  details["launch_ps"] == start and details["capture_ps"] == end and
                  cells[details["from"]]["name"] == src, "propagated clocks")
            if pin == "ARST":
                check(details["release_rising"] is False, "high reset polarity")
            if fault:
                check(row["slack_ps"] is None and fault in row["missing"], "gap not localized")
                return None
            check(row["missing"] is None and row["slack_ps"] == str(want), "slack "+name+" "+target+" "+arc)
            check([v["delay_ps"] for v in details["arcs"]] ==
                  [registers[launch]["tcq"][index], limit], "wrong endpoint arc")
            return want

        checks["setup_ps"] = path(front, back, "D", "setup", data["link"], data["pair"][0],
                                  "(max)" if case == "late" and name == "slow" else None)
        checks["hold_ps"] = path(front, back, "D", "hold", data["link"], data["pair"][1],
                                 "missing hold" if case == "hold" and name == "fast" else None)
        for role in (front, back):
            for kind in ("recovery","removal"):
                raw = rows[role,"ARST",kind]
                check(raw["path"]["release_rising"] and raw["slack_ps"] is None and
                      "missing asynchronous release budget" in raw["missing"], "unbudgeted button")
        if full:
            results = {"recovery":[], "removal":[]}
            for signal, measured in registers.items():
                if signal in (FRONT, BACK):
                    continue
                check(wires[signal]["inputs"]["ARST"] == wires[back]["outputs"]["Q"], "release endpoint")
                for i, arc in enumerate(("recovery", "removal")):
                    gap = "missing removal" if (case, name, signal, arc) == ("gap", "slow", "pad", "removal") else None
                    value = path(back, signal, "ARST", arc, measured["reset"], measured["checks"][i], gap)
                    if value is not None:
                        results[arc].append(value)
            for kind, values in results.items():
                checks[kind] = dict(count=len(values), minimum_ps=min(values), maximum_ps=max(values),
                                    negative=sum(v < 0 for v in values))
        known = [r for r in rows.values() if r["slack_ps"] is not None]
        omitted = int((case,name) in (("late","slow"), ("hold","fast"), ("gap","slow")))
        target = (52 if full else 2)-omitted
        if data_paths:
            checks["data"] = data_replay(case, name, physical_cells, rows, cells)
            target += checks["data"]["known"]-2  # stage-to-stage is already counted above.
        if board:
            for signal in registers:
                for kind in ("pulse_high", "pulse_low"):
                    check("missing pulse requirement" in rows[signal, "CLK", kind]["missing"], "pulse width")
            for kind, index in (("setup",2), ("hold",0)):
                led = rows["led", "I", kind]
                check("unconstrained output led" in led["missing"] and "missing comb" in led["missing"],
                      "LED boundary")
                check([a["delay_ps"] for a in led["path"]["arcs"]] == [registers["pad"]["tcq"][index], None]
                      and led["path"]["launch_ps"] == insertion("pad", index), "clock to external LED")
        check(len(known) == target, "known path coverage")
        check(table["negative_slack"] == sum(int(r["slack_ps"]) < 0 for r in known), "negative count")
        check(table["missing"] == len(rows)+len(extra)-len(known), "missing check count")
        checks.update(known=len(known), missing=table["missing"], checks=len(table["checks"]),
                      additional_gap_witnesses=len(extra))
        result[name] = checks
    return result


def connections(case):
    folder = Path("/native", case, "delivery")
    cells = json.loads((folder/"circuit.json").read_text())["cells"]
    sites = json.loads((folder/"report.json").read_text())["device_bindings"]["sites"]
    indices = json.loads((folder/"layout.json").read_text())["sites"]
    placed = {sites[s]["name"]: c for s,c in zip(indices, cells, strict=True)}
    drivers = {wire:(site, pin) for site,c in placed.items() for pin,wire in c["outputs"].items()}
    return {site:(c["kind"], c["params"], {pin:drivers[wire] for pin,wire in c["inputs"].items()})
            for site,c in placed.items()}


def main():
    placed, measurements = samples()
    summary = dict(measured_clocks=len({v[0] for v in placed.values()}), registers=len(placed),
                   sdf_failures=["wrong SDF driver", "IOPATH missing or wrong edge"])
    for case in ("original", "late", "hold", "divider", "gap", "complete_paths", "no_inverter",
                 "no_early", "no_carry", "board"):
        summary[case] = verify(case, measurements, placed)
    probe = connections("complete_paths")
    for i in range(23):
        check(probe.pop(f"q{i}") == ("output", [], {"I":(f"reg{i}","Q")}), "probe source")
    actual = connections("board")
    check(probe == actual, "logic or wiring changed")
    changed = connections("changed-board")
    check(actual.keys() == changed.keys() and [s for s in actual if actual[s] != changed[s]] == ["ten"],
          "changed terminal")
    check(Path("/native/changed-board/delivery/image.bit").read_bytes() == b"\x04\x00", "KEY=2")
    summary["three_ports"] = dict(sites=len(actual), removed_probes=23, changed_row=[3,2],
                                  measurements=summary.pop("board"))
    for case, repeated in (("original","restored"), ("divider","restored-divider"),
                           ("complete_paths","restored-complete_paths"), ("board","restored-board")):
        for file in ("circuit.json", "layout.json", "image.bit", "report.json"):
            check(Path("/native", case, "delivery", file).read_bytes() ==
                  Path("/native", repeated, "delivery", file).read_bytes(), "not restored")
    summary["restored"] = True
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
