"""Replay one dedicated register from the physical byte and independent stimulus."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage133bind.sandbox import isolate
from experiments.stage175.native.verify import require
from experiments.through197.kits.models import PACK, implement, invoke

HERE = Path(__file__).resolve().parent
EXPECTED = {
    "capture": (0x1f, "sdff_high_0_ce_high", "001111100110",
                (927, 15, 937, 11, 913, 18, 318, 635, 376, 566)),
    "release": (0x3f, "adff_low_1_ce_low_falling", "110001111001",
                (327, 615, 337, 611, 316, 610, 918, 35, 376, 566)),
}


def stimulus(active_low):
    # Positive fixture: rising, reset and enable high, reset to zero.
    # Complement all four levels for the negative fixture. The clock is
    # deliberately stopped for the second reset assertion at index 6.
    levels = ("0101", "1101", "0011", "1011", "0000", "1000", "1101",
              "0101", "1101", "0011", "1011", "0010", "1111")
    return [tuple(int(bit) ^ active_low for bit in key) for key in levels]


def replay(word, vectors):
    # A disconnected control is inactive; absent data/output is unknown.
    falling = bool(word & 32)
    level = int(not falling)
    previous, q = None, "?"
    samples = []
    for clk, rst, en, d in vectors:
        edge = bool(word & 1) and previous == 1-level and clk == level
        if word & 8 and rst == level and (falling or edge):
            q = str(int(falling))
        elif edge and word & 4 and en == level:
            q = str(d) if word & 2 else "?"
        previous = clk
        samples.append(q if word & 16 else "?")
    return "".join(samples[1:])


def simulate(exe, source, vectors, trace):
    events = []
    for i, values in enumerate(vectors):
        event = dict(inputs=dict(zip(("clk", "rst", "en", "d"), values, strict=True)))
        if i:
            event["expect"] = dict(q=int(trace[i-1]))
        events.append(json.dumps(event)+"\n")
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root/"sample.xum").write_bytes(source)
        proc = subprocess.run([*isolate(exe, root), "/xumi", "sample.xum", "--events", "-"],
                              input="".join(events), capture_output=True, text=True, timeout=60)
    require(proc.returncode == 0, proc.stderr)
    result = json.loads(proc.stdout.splitlines()[-1])
    require(result == dict(engine="interpreter", checked=12, events=13, status="ok"), result)


def margins(report, falling):
    rows = report["timing_analysis"]["scenarios"]["corners"]["nominal"]["checks"]
    values = {row["pin"]+"."+row["check"]: int(row["slack_ps"]) for row in rows}
    reset = ("ARST.recovery", "ARST.removal") if falling else ("SRST.setup", "SRST.hold")
    keys = ("D.setup", "D.hold", "EN.setup", "EN.hold", *reset, "I.setup", "I.hold",
            "CLK.pulse_high", "CLK.pulse_low")
    require(len(rows) == len(keys) and values.keys() == set(keys), values)
    for row in rows:
        if row["pin"] == "CLK":
            continue
        launch, capture = (not falling, False) if row["pin"] == "I" else (True, not falling)
        require(row["launch_rising"] == launch and row["capture_rising"] == capture, row)
        if row["pin"] == "ARST":
            require(row["path"]["release_rising"] is True, row)
    return tuple(values[k] for k in keys)


def register_controls(exe):
    device = (HERE/"device.toml").read_bytes()
    _, package = invoke(exe, {"data/device.toml": device}, "device", "compile", "data", "--out", "out")
    results = {}
    flags = ("--opt", "timing-3")
    for top, (byte, kind, trace, expected) in EXPECTED.items():
        falling = top == "release"
        source = (HERE/(top+".xum")).read_bytes()
        pins = (HERE/("release-pins.json" if falling else "pins.json")).read_bytes()
        levels = stimulus(falling)
        simulate(exe, source, levels, trace)

        def deliver(data, error=None):
            return implement(exe, data, top+".xum", source, pins, *flags, error=error)

        image, report = deliver(device)
        require(image == bytes([byte]) and replay(image[0], levels) == trace, (top, image.hex()))
        require(report["resources"] == {"input": 3, "output": 1, "clock": 1, kind: 1}, report["resources"])
        require(margins(report, falling) == expected, (top, margins(report, falling)))
        broken = {}
        for bit in range(6):
            bad = replay(image[0] ^ (1 << bit), levels)
            require(bad != trace, (top, bit))
            broken[bit] = next(i for i, (a, b) in enumerate(zip(bad, trace, strict=True), 1) if a != b)

        if falling:
            faults = [("recovery", b"force = 18", b"force = 335", "negative slack -1 ps"),
                      ("removal", b"negative.removal.force = 6", b"", "missing removal")]
        else:
            faults = [("enable", b"gate=3, force", b"gate=15, force", "negative slack -1 ps"),
                      ("reset", b"force=17", b"force=931", "negative slack -1 ps"),
                      ("hold", b"gate=3, force", b"force", "missing hold"),
                      ("priority", b'priority = "reset"', b'priority = "enable"', "priority"),
                      ("selector", b"bit=5,value=false", b"bit=5,value=true", "distinguishing selector"),
                      ("clock", b'edge = "rising"', b'edge = "falling"', "E_IMPLEMENT"),
                      ("input", b'from="enable", to="e"', b'from="data", to="e"', "E_IMPLEMENT")]
            _, limit = deliver(device.replace(b"force=17", b"force=930"))
            require(margins(limit, False)[4] == 0, "expected zero reset margin")
        rejected = {}
        for tag, old, new, reason in faults:
            require(old in device, tag)
            rejected[tag] = deliver(device.replace(old, new, 1), error=reason)
        restored, final = deliver(package[PACK])
        require(restored == image and margins(final, falling) == expected, "failed restoration")
        results[top] = dict(image=image.hex(), mode=kind, expected_q=trace, slack_ps=expected,
                            fault_first_event=broken, rejected=rejected, restored=restored.hex())
    return results
