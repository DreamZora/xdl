"""Read native selector words with Mistral's node tables, not Xumi layouts."""

from itertools import product
import json
from pathlib import Path

from experiments.through197.kits.models import PACK, check_bundle, invoke
from .common import Difference, check
from .cyclone import PART, package
from .cv_window import B1, B2, HCLK, MUXES, SCLK


HERE = Path(__file__).with_name("cv-select")
BINDING = json.loads((HERE / "pins.json").read_text())
PAIR = BINDING["pins"]
OUTPUTS = dict(zip("xy", HCLK))


def replay(raw, groups, inv, expected):
    check("bytes", len(raw), 4)
    word = int.from_bytes(raw, "little")
    sources = {}
    for dst in MUXES:
        group = groups[dst]
        value = (word >> group["base"]) & ((1 << group["width"]) - 1)
        if value == group["default"]:
            continue
        matches = [src for src, code in group["sources"].items() if code == value]
        if len(matches) != 1:
            raise Difference(dst + " code", value, "one connected source or default")
        sources[dst] = matches[0]

    # Trace from both outputs. Only the two previously checked taps are
    # visible. A legal choice outside them must not be treated as idle.
    paths = {}
    for dst in HCLK:
        if dst not in sources:
            continue
        tap = sources[dst]
        if tap not in B2:
            raise Difference(dst + " branch", tap, B2)
        index = B2.index(tap)
        sector = SCLK[index]
        if sector not in sources:
            raise Difference(dst + " upstream", sector, "connected sector")
        paths[dst] = [sources[sector], sector, B1[index], tap, dst]
    check("active outputs", sorted(paths), sorted(expected))

    boundary = sorted(src for s in SCLK for src in groups[s]["sources"])
    check("independent inputs", len(set(boundary)), 6)
    for row in range(64):
        stimulus = {src: (row >> i) & 1 for i, src in enumerate(boundary)}
        for dst, path in paths.items():
            value = stimulus[path[0]]
            for node in path[1:]:
                value ^= inv[node]
            check(f"{dst} row {row}", value, 1 - stimulus[expected[dst]])
    check("active sectors", sorted(s for s in SCLK if s in sources),
          sorted({path[1] for path in paths.values()}))
    check("decoded sources", {dst: path[0] for dst, path in paths.items()}, expected)
    return paths


def deliver(exe, data, name, pins, *flags, error=None, package_id=BINDING["package"]):
    design = name + ".xum"
    binding = json.dumps(dict(BINDING, pins=pins, package=package_id)).encode()
    inputs = {**data, design: (HERE / design).read_bytes(), "pins.json": binding}
    result = invoke(exe, inputs, "implement", design, "--device-data", "data",
                    "--pins", "pins.json", "--out", "out", *flags, error=error)
    if error:
        return result
    report, files = result
    check_bundle(report, files, binding)
    return files


def cases(groups):
    for s in SCLK:
        for src in groups[s]["sources"]:
            for dst in HCLK:
                yield "single", dict(a=src, x=dst)
            yield "fork_pair", dict(a=src, **OUTPUTS)
    for a, b in product(*(groups[s]["sources"] for s in SCLK)):
        yield "pair", dict(a=a, b=b, **OUTPUTS)
        yield "pair", dict(a=a, b=b, x=HCLK[1], y=HCLK[0])


def exercise(exe, audit, groups, inv, record):
    record["model"] = PART
    record["identity"] = package(audit)
    direct = {"data/device.toml": (HERE / "device.toml").read_bytes()}
    receipt, files = invoke(exe, direct, "device", "compile", "data", "--out", "out")
    check("compiled shape", [receipt[k] for k in ("wires", "sites", "switches", "bits")],
          [14, 14, 8, 32])
    packed = {"data/" + PACK: files[PACK]}
    record["compile"] = receipt
    record["order"] = sorted(src for s in SCLK for src in groups[s]["sources"])
    deliveries = record["deliveries"] = []
    words = {}

    def produce(name, pins):
        outputs = {pins["x"]: pins["a"]}
        if "y" in pins:
            outputs[pins["y"]] = pins.get("b", pins["a"])
        for data in (direct, packed):
            result = deliver(exe, data, name, pins)
            image = result["image.bit"]
            paths = replay(image, groups, inv, outputs)
            report = json.loads(result["report.json"])
            inputs = len(set(outputs.values()))
            count = 2 * inputs + len(outputs)
            check("instances", report["resources"],
                  {"input": inputs, "output": len(outputs), "truth:10": inputs})
            check("timing", [report[k] for k in ("timing", "switches", "unknown_switch_delays")],
                  ["not_verified", count, count])
            check("missing paths", report["timing_analysis"]["coverage"]["missing_paths"],
                  len(outputs))
            if data is direct:
                original = result
            else:
                for key in ("image.bit", "layout.json", "circuit.json"):
                    check("direct vs compiled " + key, result[key] == original[key], True)
        if pins == PAIR and "example" not in record:
            record["example"] = {key: json.loads(result[key]) for key in ("layout.json", "circuit.json")}
        deliveries.append(dict(design=name, pins=pins, bytes=image.hex(), paths=paths,
                               vectors_per_delivery=64, unknown_switch_delays=count))
        return image

    for name, pins in cases(groups):
        words[tuple(sorted(pins.items()))] = produce(name, pins)
    check("distinct configurations", len(set(words.values())), 36)
    base = words[tuple(sorted(PAIR.items()))]
    swapped = words[tuple(sorted(dict(PAIR, x=PAIR["y"], y=PAIR["x"]).items()))]
    fanout = words[tuple(sorted(dict(a=PAIR["a"], **OUTPUTS).items()))]
    check("hand calculation", [x.hex() for x in (base, swapped, fanout)],
          ["8208c200", "82184010", "020a4210"])

    expected = {HCLK[0]: PAIR["a"], HCLK[1]: PAIR["b"]}
    arguments = (groups, inv, expected)

    def change(image, dst, code):
        field = groups[dst]
        shift = field["base"]
        cleared = int.from_bytes(image, "little") & ~(((1 << field["width"]) - 1) << shift)
        return (cleared | (code << shift)).to_bytes(4, "little")

    audit.reject("bytes", 3, replay, base[:-1], *arguments)
    audit.reject(SCLK[1] + " code", 2, replay, change(base, SCLK[1], 2), *arguments)
    audit.reject(HCLK[0] + " branch", "SCLKB2.015.018.0092", replay,
                 change(base, HCLK[0], 5), *arguments)
    audit.reject(SCLK[1] + " code", 0, replay, change(fanout, SCLK[1], 0),
                 groups, inv, dict.fromkeys(HCLK, PAIR["a"]))
    # Both HCLKs now pick B2.0008. When all RCLKs are low the outputs
    # agree; raising RCLK.0018 must expose the misroute.
    toggle = 1 << record["order"].index(PAIR["a"])
    audit.reject(f"{HCLK[0]} row {toggle}", 1, replay, change(base, HCLK[0], 6), *arguments)
    detected = record["bit_flips"] = []
    for bit in range(32):
        corrupted = bytearray(base)
        corrupted[bit // 8] ^= 1 << (bit % 8)
        try:
            replay(corrupted, *arguments)
        except Difference as error:
            detected.append(dict(bit=bit, **error.detail))
        else:
            raise ValueError(f"undetected change to CRAM observation bit {bit}")

    rejected = record["producer_errors"] = {}
    conflict = "no feasible placement and routing"
    for dst in SCLK:
        a, b = tuple(groups[dst]["sources"])[:2]
        rejected[dst] = deliver(exe, packed, "pair", dict(a=a, b=b, **OUTPUTS), error=conflict)
    raw = direct["data/device.toml"]
    target = f'from = "{B1[0]}"\nto = "{B2[0]}"\ninvert = true'.encode()
    check("B2 driver", raw.count(target), 1)
    bad = raw.replace(target, target.replace(b"true", b"false"))
    rejected["polarity"] = deliver(exe, {"data/device.toml": bad}, "pair", PAIR, error=conflict)
    start = raw.index(f'[[switches]]\nname = "{B2[0]}->{HCLK[0]}"'.encode())
    broken = raw[:start] + raw[raw.index(b"[[switches]]", start + 1):]
    rejected["open"] = deliver(exe, {"data/device.toml": broken}, "pair", PAIR, error=conflict)
    rejected["package"] = deliver(exe, packed, "pair", PAIR, error="part/package mismatch",
                                  package_id="U23")
    rejected["timing"] = deliver(exe, packed, "pair", PAIR, "--opt", "timing-2",
                                 error="no early/late timing scenarios")
    restored = produce("pair", PAIR)
    check("restored", restored.hex(), base.hex())
    record.update(status="pass", restored=restored.hex(), rbf="not_run", board="not_run")
