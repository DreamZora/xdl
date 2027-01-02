"""Exercise a sparse pin assignment in each isolated delivery, then replay physical rows."""
from fractions import Fraction
import json
from pathlib import Path

from experiments.stage175.native.verify import require
from experiments.stage185.hardware.audit import Choice, check_paths
from experiments.through197.kits.models import PACK, check_bundle, invoke

HERE = Path(__file__).resolve().parent
NATURAL = b'inputs = ["A","B","C","D","E"]'
ADAPTED = b'inputs = ["D","B","A","C","E"]'


def edit(data, before, after):
    require(data.count(before) == 1 and before != after, before)
    return data.replace(before, after)


def replay(image, swapped):
    require(len(image) == 5 and image[4] in (0x1e, 0x2e), "selector or driver")
    # I4, I0, I3, I2, I1 form the address, least significant pin first.
    # I3 receives pad 1 via two inverters; I1 receives pad 2 directly.
    for row in range(32):
        one, two = (row >> 2) & 1, (row >> 4) & 1
        request, inhibit = (two, one) if swapped else (one, two)
        expected = request & (1 - inhibit)
        require((image[row // 8] >> (row % 8)) & 1 == expected, f"row {row}")
    return "slow" if image[4] == 0x1e else "fast"


def verify(report, files, profile, *, adapted=False, swapped=False):
    image = files["image.bit"]
    exit_name = replay(image, swapped)
    require(exit_name == ("slow" if profile.startswith("area") else "fast"), (profile, image.hex()))
    first, second = ("inhibit", "request") if swapped else ("request", "inhibit")
    tracks, late = (2, 800) if exit_name == "slow" else (6, 200)
    choice = Choice({}, set(), tracks, Fraction(tracks, 10), {
        (first, "permit_out"): dict(setup=1000 - late, hold=30),
        (second, "permit_out"): dict(setup=1010 - late, hold=25),
    }, dict(setup=1000, hold=5))
    opt = report["optimization"]
    require(opt["opt"] == profile and report["switches"] == 4, profile)
    winner, = [c for c in opt["candidates"] if c["key"] == opt["winner"]]
    require(winner["occupied"] == {"tracks": tracks} and Fraction(winner["area"]) == choice.area
            and Fraction(winner["timing"]) == choice.timing()
            and tuple(map(Fraction, winner["score"])) == choice.score(profile), winner)
    cells = json.loads(files["circuit.json"])["cells"]
    check_paths(report["timing_analysis"], cells, choice)
    pads = {c["name"]: c["outputs"]["O"] for c in cells if c["kind"] == "input"}
    lut, = [c for c in cells if c["kind"] == "lut"]
    pin = "I0" if adapted else "I3"
    require(lut["inputs"] == {pin: pads[first], "I1": pads[second]}, lut)
    require(len(lut["params"]) == 32, "table size")
    paths = json.loads(files["layout.json"])["routes"]
    edges = {(s["from"], s["index"]): s["name"] for s in report["device_bindings"]["switches"]}
    for net, route in ((pads[first], ["invert", "restore"]), (pads[second], ["only"]),
                       (lut["outputs"]["O"], [exit_name])):
        require(sorted(edges[tuple(h)] for h in paths[str(net)]) == route, (net, route, paths))
    return dict(image=image.hex(), route=exit_name, latest_ps=late, tracks=tracks, rows=32)


def reachable(exe):
    device = (HERE/"device.toml").read_bytes()
    legacy = edit(device, NATURAL, ADAPTED)
    source = (HERE/"permit.xum").read_bytes()
    original = (HERE/"pins.json").read_bytes()
    reversed_pins = edit(original, b'"request": "1", "inhibit": "2"', b'"request": "2", "inhibit": "1"')
    _, package = invoke(exe, {"data/device.toml": device}, "device", "compile", "data", "--out", "out")

    def deliver(data, profile, pins=original, error=None):
        part = PACK if data == package[PACK] else "device.toml"
        result = invoke(exe, {"data/"+part: data, "pins.json": pins, "permit.xum": source},
                        "implement", "permit.xum", "--pins", "pins.json", "--device-data", "data",
                        "--seed", "1", "--opt", profile, "--out", "out", error=error)
        if error:
            return result
        report, files = result
        check_bundle(report, files, pins)
        return report, files

    winners = {}
    for family in ("area", "balanced", "timing"):
        for level in (1, 2, 3):
            profile = f"{family}-{level}"
            control = verify(*deliver(legacy, profile), profile, adapted=True)
            report, files = deliver(device, profile)
            winners[profile] = verify(report, files, profile)
            require(winners[profile] == control, (profile, "physical input permutation"))
    before = files
    swapped = verify(*deliver(package[PACK], "timing-3", reversed_pins), "timing-3", swapped=True)

    errors = {}
    for case, old, new in (
        ("cut", b'from="neg",to="u3"', b'from="neg",to="u1"'),
        ("reversed", b'from="neg",to="u3"', b'from="u3",to="neg"'),
        ("polarity", b'invert=true,writes=[{bit=35', b'invert=false,writes=[{bit=35'),
        ("short", b'bit=32,value=true', b'bit=32,value=false'),
        ("conflict", b'{bit=35,value=true}', b'{bit=35,value=true},{bit=33,value=false}'),
    ):
        errors[case] = deliver(edit(device, old, new), "timing-3", error="E_IMPLEMENT")

    wrong = edit(device, b'address=["E","A","D","C","B"]', b'address=["E","A","B","C","D"]')
    _, bad = deliver(wrong, "timing-3")
    try:
        replay(bad["image.bit"], False)
    except ValueError as error:
        require(str(error) == "row 4", str(error))
        errors["wrong_axis"] = str(error)
    else:
        raise ValueError("wrong physical address order went undetected")

    report, restored = deliver(package[PACK], "timing-3")
    verify(report, restored, "timing-3")
    for name in ("image.bit", "layout.json", "circuit.json"):
        require(restored[name] == before[name], "failed to restore "+name)
    return dict(winners=winners, swapped=swapped, rejected=errors, restored=restored["image.bit"].hex())
