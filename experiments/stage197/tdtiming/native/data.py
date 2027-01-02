"""Map the measured divider data paths to the fixed observation graph.

Store path-local timing on independent site modes. Never infer unobserved
switch delays or read STA slacks as inputs. All values stay in the sandbox.
"""
from pathlib import Path
import re

from frames import check
from paths import sdf


def endpoints(text):
    """Resolve physical pin identities independently of each net's SDF values."""
    owner = {}
    for net in text.split("\n\tnet ")[1:]:
        for instance, pin in re.findall(r"^\s*([^,\s]+), (\S+), \[\d+,\d+\] ;$", net, re.M):
            terminal = instance+"."+pin
            check(terminal not in owner, "overlapping physical terminal")
            owner[terminal] = net.splitlines()[0].strip()
    return owner


def business(table, placed, owners, corner, projection):
    net, cell, limits = sdf(Path("/"+corner+".sdf").read_text())
    upstream = {dst: src for src, dst in net}
    check(len(upstream) == len(net), "two SDF drivers")
    inputs, arcs, checks = set(), set(), set()
    cells = projection["cells"]
    sites = {s["name"]: s for s in table["sites"]}

    def wire(src, dst):
        check(owners[src] == owners[dst] and upstream[dst] == src, "SDF and PNL sources disagree")
        check((src, dst) not in inputs, "repeated receiving pin")
        inputs.add((src, dst))
        return net[src, dst]

    def local(src, dst):
        check((src, dst) not in arcs, "duplicate local arc")
        arcs.add((src, dst))
        return cell[src, dst]

    def requirements(pin, clk):
        result = []
        for kind in ("setup", "hold"):
            axis, bound = limits[pin, kind]
            check(axis == clk and (pin, kind) not in checks, "wrong capture clock or duplicate")
            checks.add((pin, kind))
            result.append(bound)
        return result

    def combine(name, pin, out, incoming, delay):
        """Actual route and the local function cost are charged exactly once."""
        lookup = cells.setdefault("path_"+name, {}).setdefault("comb", {}).setdefault(pin, {})
        check(out not in lookup, "duplicate normalized data arc")
        early, late = (a+b for a,b in zip(incoming, delay, strict=True))
        check(0 < early <= late, "invalid effective data envelope")
        lookup[out] = [early, late]

    def capture(name, pin, setup, hold):
        receiver = cells["receiver_"+name]
        receiver.setdefault("setup", {})[pin] = setup
        receiver.setdefault("hold", {})[pin] = hold

    def driver(signal):
        instance, lane = placed[signal]
        return f"{instance}.q[{lane}]"

    def entry(name, pin, src, dst, clk):
        # MI and both pad inputs have a distinct wire and a distinct check.
        edge = sites[name]["pins"][pin]
        projection["switches"][edge] = list(wire(src, dst))
        capture(name, pin, *requirements(dst, clk))

    def folded(gate, register, signal, data, enable):
        # The SDF has two SETUPHOLD entries, not two IOPATHs followed
        # by a shared SETUPHOLD. Keep their separate signed costs per pin.
        instance, lane = placed[signal]
        for pin, physical, src in (("a","d",data), ("b","c",enable)):
            dst = f"{instance}.{physical}[{lane}]"
            setup, hold = requirements(dst, instance+".clk")
            combine(gate, pin, "p", wire(src, dst), (-hold, setup))
        # Both endpoint requirements were already included above.
        capture(register, "d", 0, 0)

    pad = placed["pad"][0]
    terminal = upstream[pad+".ce"]
    inv = upstream[pad+".do[0]"]
    entry("pad", "en", terminal, pad+".ce", pad+".osclk")
    entry("pad", "d", inv, pad+".do[0]", pad+".osclk")
    folded("toggle", "lit", "lit", driver("lit"), terminal)

    # Work backwards through the real LUT outputs, using the consumer
    # to distinguish two independent functions in the same slice.
    def gate(name, output, pins):
        instance, lane = re.fullmatch(r"([^.]+)\.f\[([01])\]", output).groups()
        sources = []
        check(set(sites[name]["pins"]) == set(pins) | {"p"}, "logic pin set")
        for pin, physical in pins.items():
            dst = f"{instance}.{physical}[{lane}]"
            src = upstream[dst]
            combine(name, pin, "p", wire(src, dst), local(dst, output))
            sources.append(src)
        return sources

    def count(i):
        return driver(f"count[{i}]")

    def nibble(name, output, bits, qualifier=False):
        pins = {p:p for p in ("abcde" if qualifier else "abcd")}
        observed = gate(name, output, pins)
        check(observed[:4] == [count(i) for i in bits], "nibble bit order")
        return observed[4:]

    check(gate("invert", inv, {"a":"d"}) == [driver("lit")], "pad data driver")
    bottom, upper = gate("terminal", terminal, {"c":"c", "d":"d"})
    low = gate("bottom", bottom, {p:p for p in "abcde"})
    check(low[:3] == [count(i) for i in (0, 1, 22)], "least significant comparison")
    nibble("nibble", low[3], range(2, 6))
    ten, = nibble("middle", low[4], range(6, 10), True)
    nibble("ten", ten, range(10, 14))
    eighteen, = nibble("upper", upper, range(14, 18), True)
    nibble("eighteen", eighteen, range(18, 22))

    # First slot uses b[0] to seed carry. A separate table in the capture
    # slice computes bit 0, so that case must not traverse b[0].
    helper, lane = placed["count[0]"]
    direct = f"{helper}.d[{lane}]"
    combine("add0", "a0", "s0", wire(count(0), direct), (0, 0))
    capture("reg0", "d", *requirements(direct, helper+".clk"))
    previous = None
    for index in range(6):
        gate_name = f"add{index}"
        start = 4*index-1 if index else 0
        width = 4 if index else 3
        first_bus = f"count$add[{max(start, 1)}]"
        head, = [p for p, name in owners.items() if name == first_bus and ".f[" in p]
        block = head.split(".")[0]
        sources = {}
        outputs = {}
        if previous is not None:
            pin = block+".fci"
            link = wire(previous, pin)
            check(link == (0, 0), "dedicated carry link")
            sources["ci"] = pin, link
        for k in range(width):
            slot = k if index else k+1
            pin = f"{block}.{'ab'[slot%2]}[{slot//2}]"
            sources[f"a{k}"] = pin, wire(count(start+k), pin)
            if not index and not k:
                continue
            endpoint = f"{block}.{('f','fx')[slot%2]}[{slot//2}]"
            outputs[f"s{k}"] = endpoint
            signal = f"count[{start+k}]"
            check(owners[endpoint] == f"count$add[{start+k}]", "sum bit order")
            reg, lane = placed[signal]
            name = f"reg{start+k}"
            if f"clear{start+k}" in sites:
                folded(f"clear{start+k}", name, signal, endpoint, terminal)
            else:
                entry(name, "d", endpoint, f"{reg}.mi[{lane}]", reg+".clk")
        if index < 5:
            previous = block+".fco"
            outputs["co"] = previous
        for pin, (src, incoming) in sources.items():
            for target, dst in outputs.items():
                if (src, dst) in cell:
                    combine(gate_name, pin, target, incoming, local(src, dst))
                else:
                    check(pin != "ci" and target != "co" and int(pin[1:]) > int(target[1:]),
                          "missing required carry arc")
    # Excludes three pad boundary wires, 15 clock and 15 reset wires, and
    # the first synchronizer link; excludes 27 tcq and two input pad arcs.
    check((len(inputs), len(arcs), len(checks)) == (95, 139, 74), "business timing coverage")


def augment(table, placed, measurements):
    owners = endpoints(Path("/design.pnl").read_text())
    wires = table["wires"]
    for site in table["sites"]:
        name = site["name"]
        desc = table["modes"][site["mode"]]
        if desc["role"] in ("adder", "logic", "fixed") and name != "zero":
            site["mode"] = "path_"+name
            table["modes"][site["mode"]] = desc
        if name == "pad":
            pins = ("d", "en")
        elif name.startswith("reg") and name != "reg0" and site["pins"]["d"].startswith("d") and not any(
                s["name"] == "clear"+name[3:] for s in table["sites"]):
            pins = ("d",)
        else:
            continue
        for pin in pins:
            key = name+"_"+pin
            check(key not in wires, "overlapping observation wire")
            wires.append(key)
            table["switches"].append({"name":key, "from":site["pins"][pin], "to":key, "writes":[]})
            site["pins"][pin] = key
    corners = table["scenarios"]["corners"]
    check(corners.keys() == measurements.keys(), "corner set")
    for label, projection in corners.items():
        business(table, placed, owners, label, projection)
