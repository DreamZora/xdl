"""A single known projection, damaged one way at a time in memory."""
from copy import deepcopy
import json

from decode import Graph, load, payload, FRAME_BITS, PACKET, WIDTH
from evaluate import evaluate, inventory
from frames import check, crc16, Difference


def flip(raw, addresses):
    changed = bytearray(raw)
    for address in addresses:
        frame, bit = divmod(address, FRAME_BITS)
        offset = 8 + PACKET*frame
        changed[offset+bit//8] ^= 128 >> (bit%8)
        prefix = raw[2:6] if frame == 0 else b""
        crc = crc16(prefix + changed[offset:offset+WIDTH])
        changed[offset+WIDTH:offset+WIDTH+2] = crc.to_bytes(2, "big")
    check(changed != raw, "unchanged mutant")
    return bytes(changed)


def renamed(original):
    device = deepcopy(original)
    wires = {w: "w"+str(i) for i, w in enumerate(device["wires"])}
    modes = {k: "m"+str(i) for i, k in enumerate(device["modes"])}
    sites = {c["name"]: "s"+str(i) for i, c in enumerate(device["sites"])}
    device["wires"] = list(reversed(wires.values()))
    device["modes"] = {modes[k]: v for k, v in device["modes"].items()}
    device["sites"].reverse()
    for c in device["sites"]:
        c["name"] = sites[c["name"]]
        c["mode"] = modes[c["mode"]]
        c["pins"] = {k: wires[v] for k, v in c["pins"].items()}
    device["switches"].reverse()
    for i, s in enumerate(device["switches"]):
        s.update({"name": "e"+str(i), "from": wires[s["from"]], "to": wires[s["to"]]})
    for group in device["groups"]:
        group["triggers"] = [sites[v] for v in group["triggers"]]
        for m in group["members"]:
            if "site" in m:
                m["site"] = sites[m["site"]]
    return device


def main():
    device, raw = load()
    data = payload(raw)
    graph = Graph(device, data)
    reference = evaluate(graph)
    check(evaluate(Graph(renamed(device), data)) == reference, "order or name dependence")
    rejected = {}

    def fail(name, problem, *, model=device, changes=None):
        # Read every frame first; a bad checksum cannot satisfy this test.
        frames = payload(flip(raw, changes)) if changes is not None else data
        try:
            evaluate(Graph(model, frames))
        except Difference as error:
            check(str(error) == problem, f"{name}: {error}")
            rejected[name] = problem
        else:
            raise Difference("accepted "+name)

    order, _ = inventory(graph)
    first = order[0]
    cell = graph.used[first]
    helper = graph.source(first, cell.mode["input"])
    inv = graph.used[helper]
    head, = [q for q in graph.names("adder")
             if graph.source(q, graph.used[q].mode["carry_in"]) == first]
    hpin = graph.used[head].mode["carry_in"]
    branch = graph.paths[head, hpin][-1]
    extra = deepcopy(device)
    extra["switches"].append(dict(graph.edges[branch], name="duplicate"))
    fail("parallel_code", "ambiguous predecessor", model=extra)
    extra = deepcopy(device)
    extra["sites"].append(dict(inv.site, name="duplicate"))
    fail("matching_site", "ambiguous predecessor", model=extra)
    extra = deepcopy(device)
    extra["switches"].append({"from": cell.site["pins"][cell.mode["output"]],
                              "to": inv.site["pins"][inv.mode["output"]], "name": "bypass", "writes": []})
    fail("hard_wire", "ambiguous predecessor", model=extra)
    for reason, key in (("carry", (head, hpin)), ("inverter", (helper, inv.inputs[0])),
                        ("reset", (first, cell.mode["async_reset"]["pin"])),
                        ("clock", (first, cell.mode["clock"]))):
        edge = graph.edges[graph.paths[key][-1]]
        # A shared one must be present for this arm as well.
        address = next(w["bit"] for w in edge["writes"] if w["value"])
        fail(reason, "no predecessor", changes=[address])
    fail("helper_truth", "no predecessor", changes=[inv.site["writes"][0]["bit"]])
    member = next(m for g in device["groups"] for m in g["members"] if not m["value"] and "resource" in m)
    fail("explicit_zero", "incorrect setting", changes=[member["bit"]])
    fail("outside", "unexplained one", changes=[next(i for i in range(len(data)*8) if i not in graph.positions)])
    pad, = [v for v in graph.used.values() if "enable" in v.mode]
    extra = deepcopy(device)
    extra["modes"][pad.site["mode"]]["enable"]["active_high"] = False
    fail("enable_polarity", "pad priority", model=extra)
    table, = [v for v in graph.used.values() if v.role == "logic"]
    old = reference["key"]
    fail("no_match", "comparison row count", changes=[table.addresses[old]])
    fail("wrong_clear", "count[12] at 6001023", changes=[table.addresses[old], table.addresses[4]])

    # A legitimate word absent from the seven public deliveries. Derive the
    # changed address from each alternative mode, not a saved bit location.
    delta = [table.addresses[old], table.addresses[2]]
    for bit in (2, 7):
        src = graph.used[order[bit]].site
        alt, = [s for s in device["sites"] if s != src and s["resources"] == src["resources"]]
        other = {w["bit"]: w["value"] for w in alt["writes"]}
        diff, = [w["bit"] for w in src["writes"] if other[w["bit"]] != w["value"]]
        delta.append(diff)
    new = evaluate(Graph(device, payload(flip(raw, delta))))
    check((new["initial"], new["key"], new["terminal"]) == (132, 2, 5998975), "independent edit")
    current, restored = load()
    check(raw == restored and evaluate(Graph(current, payload(restored))) == reference, "restoration")
    print(json.dumps(dict(rejections=rejected, reordered=True, renamed=True, restored=True,
                          new_word={k: new[k] for k in ("initial", "key", "terminal", "states", "mismatches")}),
                     indent=2))


if __name__ == "__main__":
    main()
