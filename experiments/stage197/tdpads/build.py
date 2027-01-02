"""Construct two offline windows from the calibration deltas, never the held-out streams."""
from copy import deepcopy
import json
from pathlib import Path
import tomllib

from frames import check
from pads import SINGLE
from selection import ALL, BOARDS, CONFIG, CONTROL, JOINED, PORTS, declaration


def settings(rows, selected):
    check(not {"drive4", "drive12"}.issubset(selected), "conflicting drive choices")
    values = {}
    changed = set()
    for key, group in rows.items():
        for addr, level in group:
            check(values.setdefault(addr, level) == level, "uncertain base")
            if key in selected:
                check(addr not in changed, "overlap")
                changed.add(addr)
    return [dict(bit=addr, value=bool(level ^ (addr in changed))) for addr, level in sorted(values.items())]


def register(selected):
    reset = "sync_reset" if "sync" in selected else "async_reset"
    mode = dict(role="register", clock="pulse", input="data", output="stored",
                edge="falling" if "fall" in selected else "rising", priority="reset",
                enable=dict(pin="gate", active_high="negative_enable" not in selected))
    mode[reset] = dict(pin="clear", value="preset" in selected, active_high="negative_reset" not in selected)
    return mode


def save(label, table, pins):
    root = Path("/model", label)
    root.mkdir()
    with (root/"device.toml").open("x") as stream:
        stream.write(declaration(table))
    with (root/"pins.json").open("x") as stream:
        json.dump(pins, stream)


def standalone(controls, initial, rows):
    pins = dict(package="probe_pads", part="observed_output", pins=PORTS)
    modes = {name: initial["modes"][name] for name in ("entry", "exit", "ref")}
    table = dict(schema=2, package=pins["package"], part=pins["part"], revision="pad-controls-1",
                 requires=["register", "frames"], bits=initial["bits"], recipe=initial["recipe"],
                 modes=modes, resources=[*PORTS, "P23"], wires=list(PORTS), sites=[])
    for name, pad in PORTS.items():
        mode = {"clk":"ref", "led":"exit"}.get(name, "entry")
        table["sites"].append(dict(name=name, x=0, y=0, pad=pad, mode=mode, pins=dict(p=name), resources=[name]))
    for key, selected in CONFIG.items():
        if key == "undo":
            continue
        modes[key] = register(selected)
        table["sites"].append(dict(name="P23_"+key, mode=key, x=1, y=0, resources=["P23"],
                                   pins=dict(pulse="clk", clear="rst", gate="enable", data="data", stored="led"),
                                   writes=settings(controls, selected)))
    save("control", table, pins)
    combined = deepcopy(table)
    combined["resources"].append("key_n")
    combined["wires"].append("key_n")
    combined["sites"].append(dict(name="key_n", x=0, y=0, pad="50", mode="entry",
                                  pins=dict(p="key_n"), resources=["key_n"]))
    for name, pad in (("clk","P34"), ("key_n","P50"), ("led","P23")):
        port, = [s for s in combined["sites"] if s["name"] == name]
        fields = {k: g for k, g in rows.items() if k not in CONTROL and SINGLE[k][0] == pad}
        port["writes"] = settings(fields, JOINED)
    save("mixed", combined, dict(pins, pins=dict(PORTS, key_n="50")))
    save("crossed", table, dict(pins, pins=dict(PORTS, enable=PORTS["data"], data=PORTS["enable"])))
    broken = deepcopy(table)
    for site in broken["sites"]:
        for item in site.get("writes", []):
            if item["bit"] == controls["negative_enable"][0][0]:
                item["value"] = not item["value"]
    save("inverted", broken, pins)


def main():
    initial = tomllib.loads(Path("/divider/device.toml").read_text())
    pads = json.loads(Path("/divider/base.json").read_bytes())
    rows = json.loads(Path("/fields.json").read_bytes())
    check(rows.keys() == SINGLE.keys() and len(settings(rows, ())) == 18, "training")
    controls = {k: rows[k] for k in CONTROL}
    standalone(controls, initial, rows)
    active = {w["bit"] for s in initial["sites"]+initial["switches"] for w in s["writes"]}
    check(len(active) == 936 and active.isdisjoint(w["bit"] for w in settings(rows, ())), "window alias")
    for key, edits in BOARDS.items():
        if key == "restore":
            continue
        table = deepcopy(initial)
        table["revision"] = "divider-pads-"+key
        sites = {s["name"]: s for s in table["sites"]}
        for name, pad in (("clk", "P34"), ("key_n", "P50"), ("led", "P23")):
            fields = {item: group for item, group in rows.items()
                      if item not in CONTROL and SINGLE[item][0] == pad}
            check(sites[name]["pad"] == pad[1:] and not sites[name]["writes"], "pad identity")
            sites[name]["writes"] = settings(fields, edits)
        check(sites["P23"]["mode"] == "replica" and not sites["P23"]["writes"], "output mode")
        sites["P23"]["writes"] = settings(controls, ())
        save(key, table, pads)
    print(json.dumps(dict(deliveries=len(ALL), controls=len(controls), combinations=32,
                          electrical_bits=len(settings(rows, JOINED))-5, total=len(active)+18)))


if __name__ == "__main__":
    main()
