"""Isolated, local-only declaration builder and independent image checker."""
import json
from pathlib import Path
import re
import sys

if not __package__:
    from fixtures import TEST
    from frames import check, crc16

TARGETS = tuple(f"{tile}z{z}" for tile in ("x3y54", "x38y4") for z in range(4))
PADS = {"clk": "34", "rst": "5", "en": "4", "data[0]": "2", "data[1]": "3",
        "q[0]": "10", "q[1]": "11"}
PART = "observed_control_pair"
PACKAGE = "direct_pins"


def declaration(site, fields, *, lanes=2):
    """One declaration per position, independent of the design and test combinations."""
    x, y, z = map(int, re.fullmatch(r"x(\d+)y(\d+)z(\d)", site).groups())
    recipe = Path("/window.toml").read_text().split("[recipe]\n")[1].split("[modes.read]")[0]
    wires = ["clock", "reset", "gate", "d0", "d1", "q0", "q1"]
    pads = ["pad_" + name for name in wires]
    resources = pads + [f"ff{i}" for i in range(lanes)]
    sections = [f"""schema=2
part="{PART}"
package="{PACKAGE}"
revision="control-r1"
requires=["register","frames"]
bits=4915136
resources={json.dumps(resources)}
wires={json.dumps(wires)}
[recipe]
{recipe}
[modes.timing]
role="clock"
output="p"
[modes.receive]
role="input"
output="p"
[modes.send]
role="output"
input="p"
"""]
    for i, (wire, pad) in enumerate(zip(wires, PADS.values(), strict=True)):
        mode = "timing" if wire == "clock" else "send" if wire.startswith("q") else "receive"
        sections.append(f"""[[sites]]
name="{pads[i]}"
mode="{mode}"
pad="{pad}"
x=0
y={i}
resources=["{pads[i]}"]
pins={{p="{wire}"}}
""")
    for code in range(32):
        edge = "falling" if code & 1 else "rising"
        control = "async_reset" if code & 2 else "sync_reset"
        high = "false" if code & 4 else "true"
        enabled = "false" if code & 8 else "true"
        initial = "true" if code & 16 else "false"
        sections.append(f"""[modes.choice{code}]
role="register"
clock="pulse"
input="mi"
output="stored"
edge="{edge}"
enable={{pin="accept",active_high={enabled}}}
{control}={{pin="force",active_high={high},value={initial}}}
priority="reset"
""")
        for lane in range(lanes):
            writes = []
            for i, (address, level) in enumerate([*fields[:4], fields[4+lane]]):
                value = bool(level ^ (code >> i & 1))
                writes.append(f'{{bit={address},value={json.dumps(value)}}}')
            sections.append(f"""[[sites]]
name="z{z}_lane{lane}_choice{code}"
mode="choice{code}"
x={x}
y={y}
resources=["ff{lane}"]
pins={{pulse="clock",mi="d{lane}",stored="q{lane}",accept="gate",force="reset"}}
writes=[{",".join(writes)}]
""")
    return "\n".join(sections)


def prepare():
    table = json.loads(Path("/prediction.json").read_bytes())
    check(set(table) == set(TARGETS), "position set")
    out = Path("/model")

    def save(name, data):
        dest = out / name
        dest.mkdir()
        with (dest / "device.toml").open("x") as f:
            f.write(data)

    for site in TARGETS:
        rows = table[site]
        check(len(rows) == len({addr for addr, _ in rows}) == 6 and
              all(0 <= addr < 4915136 and val in (0, 1) for addr, val in rows), "field geometry")
        save(site, declaration(site, rows))
    site = TARGETS[0]
    rows = table[site]
    save("absent", declaration(site, rows, lanes=1))
    save("priority", declaration(site, rows).replace('priority="reset"', 'priority="enable"'))
    save("crossed", declaration(site, rows[:4] + rows[4:][::-1]))
    flipped = [row.copy() for row in rows]
    flipped[3][1] ^= 1
    save("opposite", declaration(site, flipped))
    with (out / "pins.json").open("x") as f:
        json.dump(dict(part=PART, package=PACKAGE, pins=PADS), f)


def inspect_mapping(root, mask):
    receipt = json.loads((root/"report.json").read_bytes())
    check(receipt["implementation"] == "native" and receipt["board"] == "not_run"
          and receipt["switches"] == 0 and receipt["pins"] == PADS
          and receipt["timing"] == "not_verified", "physical boundary")
    cells = json.loads((root/"circuit.json").read_bytes())["cells"]
    check(len(cells) == 9 and receipt["timing_analysis"]["signoff"] == "not_verified", "cell count")
    signals = {c["name"]: c for c in cells}
    inputs = {name: signals[name]["outputs"]["O"] for name in ("clk", "data[0]", "data[1]", "rst", "en")}
    check(len(set(inputs.values())) == 5, "input alias")
    check(signals["clk"]["kind"] == "clock", "clock role")
    pin = "ARST" if mask & 2 else "SRST"
    for lane in range(2):
        q = signals[f"held[{lane}]"]
        out = signals[f"q[{lane}]"]
        check(out["kind"] == "output" and q["outputs"] == {"Q": out["inputs"]["I"]}, "output pairing")
        check(q["inputs"] == {"D": inputs[f"data[{lane}]"], "EN": inputs["en"],
                              pin: inputs["rst"], "CLK": inputs["clk"]}, "direct controls")
        kind = "adff" if mask & 2 else "sdff"
        polarity = "low" if mask & 4 else "high"
        ce = "low" if mask & 8 else "high"
        initial = (mask >> (4+lane)) & 1
        edge = "_falling" if mask & 1 else ""
        expected = f"{kind}_{polarity}_{initial}_ce_{ce}{edge}"
        check(q["kind"] == expected, "selected control mode")
    check(len({signals[f"held[{i}]"]["outputs"]["Q"] for i in range(2)}) == 2, "state alias")


def audit():
    import projection
    from reader import observe, decode
    from readback import delta, reject

    def compare(data, rows, mask):
        decode(data, rows, mask)
        population = sum(int.from_bytes(group, "big").bit_count() for group in data)
        expected = sum(level ^ (mask >> i & 1) for i, (_, level) in enumerate(rows))
        check(population == expected, "unclaimed field")

    table = json.loads(Path("/prediction.json").read_bytes())
    report = {}
    faults = []
    for site in TARGETS:
        fields = table[site]
        changed = []
        for mask in TEST:
            root = Path("/native", site, str(mask), "delivery")
            raw = (root / "image.bit").read_bytes()
            actual = projection.frames(raw)
            inspect_mapping(root, mask % 64)
            compare(actual, fields, mask % 64)
            vendor, topology, _ = observe("/controls", site, mask)
            decode(vendor, fields, mask)
            if mask == 0:
                base, origin, first, reference = actual, vendor, raw, topology
            check(topology == reference, "changed reference topology")
            movement = delta(actual, base)
            check(movement == delta(vendor, origin), "full payload delta")
            changed.append(sum(x.bit_count() for x in movement.values()))
            if site == TARGETS[0] and mask == 0:
                # Additional change outside the six addresses, with a valid local checksum.
                damaged = bytearray(raw)
                offset = next(n for n in range(8, 496) if 8*(n-8) not in {v[0] for v in fields})
                damaged[offset] ^= 128
                damaged[496:498] = crc16(raw[2:6] + damaged[8:496]).to_bytes(2, "big")
                faults.append(reject("unclaimed field", compare, projection.frames(damaged), fields, 0))
                for name, fault_mask in (("crossed", 41), ("opposite", 0)):
                    folder = Path("/faults", name, "delivery")
                    inspect_mapping(folder, fault_mask)
                    wrong = projection.frames((folder/"image.bit").read_bytes())
                    faults.append(reject("control value", compare, wrong, fields, fault_mask))
                compare(actual, fields, 0)
        check(changed == [0, 6, 3, 3, 0] and raw == first, "rollback")
        report[site] = changed
    return dict(controls=report, generated=len(TARGETS)*len(TEST), fields=6*len(TARGETS)*len(TEST),
                packets_per_projection=1260, payload_frames=1259, bytes_per_projection=len(raw),
                negative=dict(extra_value=faults[0], reset_lane=faults[1], enable_polarity=faults[2]),
                rollback=True, timing="not_verified", board="not_run")


if __name__ == "__main__":
    if __file__ != "/generate_check.py":
        raise SystemExit("use python3 -B -m experiments.stage197.tdclock.generate")
    if sys.argv[1] == "prepare":
        prepare()
    elif sys.argv[1] == "audit":
        print(json.dumps(audit(), indent=2))
