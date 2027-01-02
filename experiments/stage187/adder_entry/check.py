"""Recover a split increment from a single byte, then audit the two physical loads."""
import json
from pathlib import Path

from experiments.stage175.native.verify import require
from experiments.through197.kits.models import PACK, check_bundle, invoke

HERE = Path(__file__).resolve().parent
PROFILES = [f"{goal}-{level}" for goal in ("area", "balanced", "timing") for level in (1, 2, 3)]
# Earliest and latest arrivals in ps; no clock or external insertion.
ARRIVALS = {"slow": ([20, 17, 16, 16], [90, 160, 180, 200]),
            "fast": ([12, 11, 10, 10], [60, 102, 112, 122])}


def replay(image):
    word, = image
    require(word & 0xfc == 0x1c, "branch, enable or reserved bit")
    outputs = []
    for a in range(8):
        carry = a & 1
        bottom = (word >> carry) & 1
        result = ((a >> 1) + carry) * 2 + bottom
        require(result == a + 1, f"input {a}: {result} != {a + 1}")
        outputs.append(result)
    return outputs


def timing(model, cells):
    require(model["status"] == "met" and model["checks"] == 16, "corner coverage")
    result = {}
    for corner, (early, late) in ARRIVALS.items():
        rows = model["corners"][corner]["checks"]
        require(len(rows) == 8, corner)
        margins = {(row["endpoint"], row["check"]): row for row in rows}
        for bit in range(4):
            pin = f"q[{bit}]"
            for kind, slack in (("setup", 1000 - late[bit]), ("hold", early[bit])):
                row = margins[pin, kind]
                require(int(row["slack_ps"]) == slack, (corner, row))
                path = row["path"]
                # All upper late arrivals use CI, but the early path uses A.
                ci = bit > 0 and kind == "setup"
                start = 0 if ci else min(bit, 2)
                require(cells[path["from"]]["name"] == f"a[{start}]", path)
                switches = [s for i in path["routes"] for s in model["routes"][i]]
                want = ["to_lut"] if bit == 0 else ["to_ci"] if ci else []
                require(switches == want, (path, switches))
                _, middle, _ = path["arcs"]
                src = "I0" if bit == 0 else "CI" if ci else f"A{start-1}"
                require(middle["from"] == src and middle["to"] == ("O", "Q0", "Q1", "QCO")[bit], middle)
        result[corner] = {kind: [int(margins[f"q[{i}]", kind]["slack_ps"]) for i in range(4)]
                          for kind in ("setup", "hold")}
    return result


def audit(report, files, profile):
    outputs = replay(files["image.bit"])
    cells = json.loads(files["circuit.json"])["cells"]
    layout = json.loads(files["layout.json"])
    require(report["switches"] == 2 and len(cells) == 10, report["resources"])
    pads = {cell["name"]: cell["outputs"]["O"] for cell in cells if cell["kind"] == "input"}
    dst = {cell["name"]: cell["inputs"]["I"] for cell in cells if cell["kind"] == "output"}
    a, b, c = [pads[f"a[{i}]"] for i in range(3)]
    helper, = [cell for cell in cells if cell["kind"] == "lut"]
    upper, = [cell for cell in cells if cell["kind"] == "adder:2:a:in:out"]
    require(helper["inputs"] == {"I0": a} and helper["outputs"] == {"O": dst["q[0]"]}
            and helper["params"] == [1, 0], helper)
    require(upper["inputs"] == {"CI": a, "A0": b, "A1": c}
            and upper["outputs"] == {"Q0": dst["q[1]"], "Q1": dst["q[2]"], "QCO": dst["q[3]"]}, upper)
    require(sorted(layout["routes"][str(a)]) == [[1, 0], [1, 1]], "missing input branch")
    opt = report["optimization"]
    winner, = [row for row in opt["candidates"] if row["key"] == opt["winner"]]
    require(opt["opt"] == profile and winner["occupied"] == {"cells": 2, "branches": 2}, winner)
    return dict(image=files["image.bit"].hex(), outputs=outputs,
                margins_ps=timing(report["timing_analysis"]["scenarios"], cells))


def adder_entry(exe):
    data = (HERE / "device.toml").read_bytes()
    source = (HERE / "increment.xum").read_bytes()
    board = (HERE / "pins.json").read_bytes()
    _, pack = invoke(exe, {"data/device.toml": data}, "device", "compile", "data", "--out", "out")

    def deliver(device, profile="timing-3", top=source, disabled=None, error=None):
        pins = board if not disabled else json.dumps(dict(json.loads(board), disabled_switches=[disabled])).encode()
        file = PACK if device == pack[PACK] else "device.toml"
        inputs = {"data/" + file: device, "increment.xum": top, "pins.json": pins}
        result = invoke(exe, inputs, "implement", "increment.xum", "--device-data", "data",
                        "--pins", "pins.json", "--seed", "1", "--opt", profile, "--out", "out", error=error)
        if error:
            return result
        report, files = result
        check_bundle(report, files, pins)
        return report, files

    reference = None
    for profile in PROFILES:
        for device in (data, pack[PACK]):
            report, files = deliver(device, profile)
            current = audit(report, files, profile)
            if reference is None:
                reference = current
                original = files
            require(current == reference, (profile, current))
            for key in ("image.bit", "layout.json", "circuit.json"):
                require(files[key] == original[key], (profile, key))
    before = files
    rejected = {}
    for switch, pin in (("to_lut", "lut_in"), ("to_ci", "carry_in")):
        deliver(pack[PACK], disabled=switch, error="E_IMPLEMENT")
        old = f'to="{pin}",'.encode()
        deliver(data.replace(old, old + b"invert=true,"), error="E_IMPLEMENT")
        rejected[switch] = ["disabled", "inverted"]
    deliver(data.replace(b'resources=["table"]', b'resources=["upper"]'), error="E_IMPLEMENT")
    rejected["shared_site"] = "E_IMPLEMENT"

    for label, table, design, expected in (
        ("missing_lut", data.replace(b"[4,20]", b"{max=20}"), source, "I0->O"),
        ("missing_carry", data.replace(b"[10,80]", b"{min=10}"), source, "CI->QCO"),
        ("late_lut", data.replace(b"[4,40]", b"[4,951]"), source, "q[0]"),
        ("late_carry", data, source.replace(b"1000ps", b"199ps"), "q[3]"),
    ):
        reason = deliver(table, top=design, error="no eligible candidate")
        require(expected in reason, reason)
        if label.startswith("late"):
            require("negative slack -1 ps" in reason, reason)
        rejected[label] = expected

    _, bad = deliver(data.replace(b"start=0", b"offsets=[1,0]"))
    require(bad["image.bit"] == b"\x1e", "wrong row fault did not reach image")
    try:
        replay(bad["image.bit"])
    except ValueError as exc:
        require(str(exc) == "input 0: 0 != 1", str(exc))
        rejected["wrong_row"] = str(exc)
    else:
        raise ValueError("swapped truth rows passed")
    report, restored = deliver(pack[PACK])
    require(restored == before and audit(report, restored, "timing-3") == reference, "recovery")
    return dict(reference, profiles=PROFILES, rejected=rejected, restored=True)
