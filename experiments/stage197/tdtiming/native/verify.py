"""Independent arithmetic on the original SDF, not the projected timing tables."""
from pathlib import Path
import json

from frames import check
from measuring import FRONT, BACK, PERIOD, samples


def verify(case, measurements):
    full = case in ("divider", "gap")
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
        rows = {(r["endpoint"], r["pin"], r["check"]):r for r in table["checks"]}
        check(len(rows) == len(table["checks"]) and table["missing"] > 0, "timing rows")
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
        check(len(known) == (52 if full else 2)-omitted, "known path coverage")
        check(table["negative_slack"] == sum(int(r["slack_ps"]) < 0 for r in known), "negative count")
        check(table["missing"] == len(rows)-len(known), "missing check count")
        checks.update(known=len(known), missing=table["missing"], checks=len(rows))
        result[name] = checks
    return result


def main():
    placed, measurements = samples()
    summary = dict(measured_clocks=len({v[0] for v in placed.values()}), registers=len(placed),
                   sdf_failures=["wrong SDF driver", "IOPATH missing or wrong edge"])
    for case in ("original", "late", "hold", "divider", "gap"):
        summary[case] = verify(case, measurements)
    for case, repeated in (("original","restored"), ("divider","restored-divider")):
        for file in ("circuit.json", "layout.json", "image.bit", "report.json"):
            check(Path("/native", case, "delivery", file).read_bytes() ==
                  Path("/native", repeated, "delivery", file).read_bytes(), "not restored")
    summary["restored"] = True
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
