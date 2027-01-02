"""All outputs here stay in the private timing directory."""
from copy import deepcopy
from pathlib import Path
import json
import tomllib

from frames import check
from measuring import FRONT, BACK, samples
from data import augment
from paths import sdf


def literal(value):
    if isinstance(value, dict):
        return "{" + ",".join(f"{k}={literal(v)}" for k,v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ",".join(map(literal, value)) + "]"
    return json.dumps(value)


def save(name, data):
    with Path("/model", name+".toml").open("x") as f:
        for key, value in data.items():
            print(key+"="+literal(value), file=f)


def window(values):
    check(min(values) > 0, "nonpositive propagation")
    return [min(values), max(values)]


def common(measure, full):
    first, second = (measure["registers"][name] for name in (FRONT, BACK))
    check(first["clock"] == second["clock"] and first["reset"] == second["reset"], "shared SI")
    sw = dict(branch=window(first["clock"]), button=window(first["reset"]), link=window(measure["link"]))
    cells = dict(ref=dict(comb=dict(PAD=dict(p=window(measure["clock_pad"])))))
    cells["get" if full else "entry"] = dict(comb=dict(PAD=dict(p=window(measure["key_pad"]))))
    q, rst, data = ("q", "rst", "d") if full else ("stored", "clear", "data")
    for name, values in (("first", first), ("second", second)):
        recovery, removal = values["checks"]
        cells[name] = dict(tcq={q: window(values["tcq"])},
                           recovery={rst: recovery}, removal={rst: removal})
    setup, hold = measure["pair"]
    cells["second"].update(setup={data:setup}, hold={data:hold})
    return dict(cells=cells, switches=sw)


def minimal(measurements):
    chain = tomllib.loads(Path("/chain.toml").read_text())
    chain["scenarios"]["corners"] = {k:common(v, False) for k,v in measurements.items()}
    save("original", chain)
    fault = deepcopy(chain)
    bound = fault["scenarios"]["corners"]["slow"]["switches"]["link"]
    fault["scenarios"]["corners"]["slow"]["switches"]["link"] = dict(min=bound[0])
    save("late", fault)
    fault = deepcopy(chain)
    del fault["scenarios"]["corners"]["fast"]["cells"]["second"]["hold"]
    save("hold", fault)
    fault = deepcopy(chain)
    fault["modes"]["first"]["edge"] = "falling"
    save("edge", fault)


def divider(placed, measurements):
    table = tomllib.loads(Path("/feedback.toml").read_text())
    table["requires"].extend(["scenarios", "routing"])
    table["revision"] = "release-branches-1"
    table["switches"] = []
    sc = tomllib.loads(Path("/chain.toml").read_text())["scenarios"]
    table["scenarios"] = sc
    sc["corners"] = {k:common(v, True) for k,v in measurements.items()}
    sites = {s["name"]:s for s in table["sites"]}

    def wire(name, driver):
        table["wires"].append(name)
        table["switches"].append({"name":name, "from":driver, "to":name, "writes":[]})

    wire("branch", "clk")
    wire("button", "key_n")
    wire("link", "stage")
    for name, which in (("stage", "first"), ("release", "second")):
        s = sites[name]
        s["pins"].update(clk="branch", rst="button")
        table["modes"][which] = table["modes"][s["mode"]]
        s["mode"] = which
    sites["release"]["pins"]["d"] = "link"

    # One physical clock terminal and one reset terminal per slice, not
    # one separate SDF path for each register occupying that slice.
    branches = {}
    for signal in [f"count[{i}]" for i in range(23)] + ["lit", "pad"]:
        src = placed[signal][0]
        number = branches.setdefault(src, len(branches))
        clk, rst = f"clock{number}", f"reset{number}"
        if clk not in table["wires"]:
            wire(clk, "clk")
            wire(rst, "release")
        name = "reg"+signal[6:-1] if signal.startswith("count[") else signal
        site = sites[name]
        role = "receiver_"+name
        table["modes"][role] = table["modes"][site["mode"]]
        site["mode"] = role
        site["pins"].update(clk=clk, rst=rst)
        for corner, data in measurements.items():
            observed = data["registers"][signal]
            target = sc["corners"][corner]
            for pin, label in ((clk, "clock"), (rst, "reset")):
                delay = window(observed[label])
                check(target["switches"].setdefault(pin, delay) == delay, "shared wire")
            recovery, removal = observed["checks"]
            target["cells"][role] = dict(tcq=dict(q=window(observed["tcq"])),
                                         recovery=dict(rst=recovery), removal=dict(rst=removal))
    check(len(branches) == 14, "release load count")
    save("divider", table)
    fault = deepcopy(table)
    del fault["scenarios"]["corners"]["slow"]["cells"]["receiver_pad"]["removal"]
    save("gap", fault)
    augment(table, placed, measurements)
    table["revision"] = "divider-paths-1"
    save("complete_paths", table)
    fault = deepcopy(table)
    del fault["scenarios"]["corners"]["slow"]["cells"]["path_invert"]["comb"]["a"]
    save("no_inverter", fault)
    fault = deepcopy(table)
    clock = fault["scenarios"]["corners"]["fast"]["switches"]
    clock["pad_en"] = dict(max=clock["pad_en"][1])
    save("no_early", fault)
    fault = deepcopy(table)
    slow = fault["scenarios"]["corners"]["slow"]["cells"]["path_add5"]["comb"]["ci"]
    del slow["s3"]
    save("no_carry", fault)
    board(table, placed["pad"][0])


def board(table, pad):
    # Removing the probe pads must not remove their internal source wires.
    table["revision"] = "three-port-1"
    table["package"] = "p3"
    probes = {f"q{i}" for i in range(23)}
    table["sites"] = [s for s in table["sites"] if s["name"] not in probes]
    table["resources"] = [r for r in table["resources"] if r not in probes]
    bindings = {"clk":"34", "key_n":"50", "led":"23"}
    for site in table["sites"]:
        if "pad" in site:
            site["pad"] = bindings[site["name"]]
    # This is a zero-length SDF port connection, not another logic
    # delay to add after the register's clock-to-opad propagation.
    for name in table["scenarios"]["corners"]:
        net, _, _ = sdf(Path("/"+name+".sdf").read_text())
        link = net[pad+".opad", "led"]
        check(link == (0, 0), "pad-to-port link")
    save("board", table)
    edge, = [edge for edge in table["switches"] if edge["name"] == "pad_en"]
    check(edge["from"] == "terminal", "wrong enable source")
    table["switches"].remove(edge)
    for corner in table["scenarios"]["corners"].values():
        del corner["switches"]["pad_en"]
    save("disconnected", table)


if __name__ == "__main__":
    positions, samples_by_corner = samples()
    minimal(samples_by_corner)
    divider(positions, samples_by_corner)
