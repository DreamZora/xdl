"""Fit a local clock fanout from one slice pair and verify bytes against the other pair."""
from collections import defaultdict
import json
from pathlib import Path
import re
import sys

from frames import check, crc16
from pins import at, changes
from projection import frames
from readback import delta, payload, reject
from trees import connect, endpoints, track

PADS = {"clk": "34", "d[0]": "2", "d[1]": "3", "q[0]": "10", "q[1]": "11"}
PART = "observed_mesh"
PACKAGE = "clock_boundary"


def load(tile, pair, mask):
    root = Path("/samples", tile, str(mask))
    rows, terminals, _ = endpoints((root/"check.pnl").read_text(), True)
    paths = connect(rows, terminals)
    clocks = [f"{tile}.slice[{z}].clk" for z in pair]
    check(set(clocks) == paths.keys() and set(terminals.values()) == {"CLK"}, "clock terminals")
    selected = [int(track(paths[name])) for name in clocks]
    check(selected == [3 * (mask >> i & 1) for i in range(2)], "clock selection")
    return payload((root/"design.bit").read_bytes()), selected


def switch(name, source, dest, values):
    writes = ",".join(f"{{bit={addr},value={json.dumps(bool(value))}}}" for addr, value in values)
    return f'{{name="{name}",from="{source}",to="{dest}",writes=[{writes}]}}'


def responses(tile, pair="12"):
    samples = [load(tile, pair, mask)[0] for mask in range(4)]
    toggles = [changes(sample, samples[0]) for sample in samples[1:]]
    groups = defaultdict(list)
    for addr in sorted(set.union(*toggles)):
        code = sum(1 << i for i, changed in enumerate(toggles) if addr in changed)
        groups[code].append((addr, at(samples[0], addr)))
    check({k: len(v) for k, v in groups.items()} == {5: 4, 6: 4, 4: 6, 7: 6}, "tap response")
    return groups


def prepare(tile):
    groups = responses(tile)
    # Group 4 changes only once both taps leave 0. Group 7 changes at
    # the first user of 3. Idle levels are not device-wide reset values.
    ones = [p for p, level in groups[4] if not level] + [p for p, level in groups[7] if level]
    links = []
    for rail in (0, 3):
        wire = f"rail{rail}"
        group = groups[4 if rail == 0 else 7]
        links.append(switch(f"feed{rail}", "pad", wire, [(p, v ^ int(rail == 3)) for p, v in group]))
        for i, half in enumerate("ml"):
            links.append(switch(f"{half}{rail}", wire, half,
                                [(p, v ^ int(rail == 3)) for p, v in groups[5+i]]))

    x, y = map(int, re.fullmatch(r"x(\d+)y(\d+)", tile).groups())
    recipe = Path("/window.toml").read_text().split("[recipe]\n")[1].split("[modes.read]")[0]
    ports = ["pad", "d0", "d1", "q0", "q1"]
    wires = ports + ["rail0", "rail3", "m", "l"]
    resources = ports + ["m", "l"]
    sites = []
    for i, (wire, pad) in enumerate(zip(ports, PADS.values(), strict=True)):
        mode = ["ref", "entry", "entry", "exit", "exit"][i]
        sites.append(f'{{name="{wire}",mode="{mode}",x=0,y={i},resources=["{wire}"],'
                     f'pad="{pad}",pins={{p="{wire}"}}}}')
    for i, half in enumerate("ml"):
        sites.append(f'{{name="{half}",mode="store",x={x},y={y},resources=["{half}"],'
                     f'pins={{pulse="{half}",data="d{i}",stored="q{i}"}}}}')
    text = declaration(ones, wires, resources, sites, links, recipe)
    folder = Path("/model", tile)
    folder.mkdir()
    with (folder/"device.toml").open("x") as stream:
        stream.write(text)


def declaration(ones, wires, resources, sites, links, recipe):
    return f"""schema=2
part="{PART}"
package="{PACKAGE}"
revision="tap-1"
requires=["register","routing","frames"]
bits=4915136
ones={json.dumps(sorted(ones))}
wires={json.dumps(wires)}
resources={json.dumps(resources)}
sites=[{",".join(sites)}]
switches=[{",".join(links)}]
[modes]
ref={{role="clock",output="p"}}
entry={{role="input",output="p"}}
exit={{role="output",input="p"}}
store={{role="register",clock="pulse",input="data",output="stored",edge="rising"}}
[recipe]
{recipe}"""


def decode(data, observed):
    # Recover physical switches using the independently selected z0,z3
    # controls. Never read the generated declaration, layout or pin file.
    base, first, second, both, undo = observed
    check(base == undo, "reference rollback")
    a, b, c = (changes(v, base) for v in (first, second, both))
    shared_new, shared_old = a & b, c - (a | b)
    taps = [a - b, b - a]
    check([len(v) for v in (*taps, shared_new, shared_old)] == [4, 4, 6, 6]
          and c == shared_old | shared_new | taps[0] | taps[1], "independent groups")

    def read(addresses):
        states = {at(base, p) ^ at(data, p) for p in addresses}
        check(len(states) == 1, "partial clock code")
        return states.pop()

    rails = [3*read(group) for group in taps]
    check(read(shared_old) == (0 not in rails) and read(shared_new) == (3 in rails),
          "trunk lifetime")
    fields = a | b | c
    check(sum(int.from_bytes(f, "big").bit_count() for f in data) == sum(at(data, p) for p in fields),
          "extra writes")
    return rails, fields


def reconcile(folder, rails):
    layout = json.loads((folder/"layout.json").read_bytes())
    cells = json.loads((folder/"circuit.json").read_bytes())["cells"]
    receipt = json.loads((folder/"report.json").read_bytes())
    check(receipt["implementation"] == "native" and receipt["timing"] == "not_verified"
          and receipt["timing_analysis"]["signoff"] == "not_verified" and receipt["board"] == "not_run"
          and receipt["pins"] == PADS and len(cells) == 7, "boundary")
    binding = receipt["device_bindings"]
    actual = {(s["from"], s["index"]): s["name"] for s in binding["switches"]}
    signals = {cell["name"]: cell for cell in cells}
    clk = signals["clk"]["outputs"]["O"]
    paths = layout["routes"][str(clk)]
    edges = {actual[tuple(hop)] for hop in paths}
    expected = {f"feed{r}" for r in rails} | {f"m{rails[0]}", f"l{rails[1]}"}
    check(edges == expected and len(expected) == len(paths) == receipt["switches"], "native branches")
    by_name = {cell["name"]: binding["sites"][site]["name"]
               for cell, site in zip(cells, layout["sites"], strict=True)}
    for i, half in enumerate("ml"):
        reg = signals[f"held[{i}]"]
        check(reg["kind"] == "dff" and by_name[reg["name"]] == half
              and reg["inputs"] == {"CLK": clk, "D": signals[f"d[{i}]"]["outputs"]["O"]}
              and reg["outputs"] == {"Q": signals[f"q[{i}]"]["inputs"]["I"]}, "physical DFF")
    return receipt["data_sha256"]


def audit(tile):
    observed, selections = zip(*(load(tile, "03", mask) for mask in range(5)), strict=True)
    summary = []
    for mask, (ref, selected) in enumerate(zip(observed, selections, strict=True)):
        folder = Path("/native", tile, str(mask), "delivery")
        raw = (folder/"image.bit").read_bytes()
        data = frames(raw)
        rails, fields = decode(data, observed)
        check(rails == selected, "decoded rails")
        check(all(at(ref, p) == at(data, p) for p in fields), "absolute field values")
        actual = reconcile(folder, rails)
        if mask == 0:
            original, first, identity = data, raw, actual
        check(identity == actual, "device changed")
        movement = delta(data, original)
        check(movement == delta(ref, observed[0]), "all-frame delta")
        summary.append(dict(rails=rails, changed=sum(w.bit_count() for w in movement.values())))
    check(raw == first and [s["changed"] for s in summary] == [0, 10, 10, 20, 0], "restoration")

    def damage(addresses):
        changed = bytearray(first)
        for p in addresses:
            packet, offset = divmod(p, 3904)
            start = 6 + 496*packet
            changed[start+2+offset//8] ^= 128 >> (offset % 8)
            data = (first[2:6] if not packet else b"") + changed[start+2:start+490]
            changed[start+490:start+492] = crc16(data).to_bytes(2, "big")
        return frames(changed)

    # Turn off the trunk while keeping the leaf selection and valid CRCs.
    old = changes(observed[3], observed[0]) - changes(observed[1], observed[0]) - changes(observed[2], observed[0])
    wrong = bytearray(first)
    wrong[496] ^= 1
    faults = [reject("CRC 0", frames, wrong),
              reject("trunk lifetime", decode, damage(old), observed),
              reject("partial clock code", decode, damage([min(fields)]), observed)]
    check(decode(frames(first), observed)[0] == [0, 0], "recovery")
    return dict(samples=summary, faults=faults, rollback=True)


if __name__ == "__main__":
    results = {}
    for source in sorted(Path("/samples").iterdir()):
        if sys.argv[1] == "prepare":
            prepare(source.name)
        elif sys.argv[1] == "audit":
            results[source.name] = audit(source.name)
    print(json.dumps(results, indent=2))
