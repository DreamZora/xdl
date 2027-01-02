"""Check two simultaneous updates against the physical byte, not the mapper."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage133bind.sandbox import isolate
from experiments.stage175.native.verify import require
from experiments.through197.kits.models import PACK, implement, invoke

HERE = Path(__file__).resolve().parent
LEVELS = "0101 1101 0011 1011 0000 1000 1101 0101 1101 0010 1010 0010 1010 0011 1011 0111 1111 0001 1001".split()
EXPECTED = "-- 00 00 11 11 11 11 11 00 00 10 10 00 00 11 11 00 00 00".split()


def simulate(exe, source):
    events = []
    for inputs, expected in zip(LEVELS, EXPECTED, strict=True):
        event = dict(inputs=dict(zip(("clk", "rst", "en", "d"), map(int, inputs), strict=True)))
        if expected != "--":
            event["expect"] = dict(p=int(expected[0]), q=int(expected[1]))
        events.append(json.dumps(event) + "\n")
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "mixed.xum").write_bytes(source)
        proc = subprocess.run([*isolate(exe, root), "/xumi", "mixed.xum", "--events", "-"],
                              input="".join(events), capture_output=True, text=True, timeout=60)
    require(proc.returncode == 0, proc.stderr)
    result = json.loads(proc.stdout.splitlines()[-1])
    require(result == dict(engine="interpreter", checked=18, events=19, status="ok"), result)


def replay(word):
    """Return the first divergent event or illegal connection, if any."""
    route = (word >> 4) & 3
    if route in (0, 3):
        return "open CE" if route == 0 else "double CE"
    previous = p = q = None
    for i, (inputs, expected) in enumerate(zip(LEVELS, EXPECTED, strict=True)):
        clk, rst, en, d = map(int, inputs)
        if previous == 0 and clk == 1:
            if rst and word & 0x80:
                p = q = 0
            else:
                if p is not None:
                    row = 2 * p + (en if word & 0x40 else 0)
                    p = (word >> row) & 1
                if en:
                    q = d
        if i and f"{p}{q}" != expected:
            return i
        previous = clk
    return None


def fault_events(word):
    faults = [replay(word ^ (1 << bit)) for bit in range(8)]
    paths = ["open CE", "double CE"] if word == 0xd6 else ["double CE", "open CE"]
    require(faults == [18, 3, 5, 12, *paths, 3, 1], faults)
    return faults


def check(image, report, profile, *, forced=False):
    thin = profile.startswith("area-") and not forced
    require(image == bytes([0xd6 if thin else 0xe6]) and replay(image[0]) is None, (profile, image))
    require(report["resources"] == {"input": 3, "output": 2, "clock": 1, "lut": 1,
                                    "sdff_high_0": 1, "sdff_high_0_ce_high": 1}, report["resources"])
    opt = report["optimization"]
    winner, = [row for row in opt["candidates"] if row["key"] == opt["winner"]]
    require(opt["opt"] == profile and winner["occupied"] == {"tracks": 2 if thin else 6}, winner)
    scenarios = report["timing_analysis"]["scenarios"]
    require(scenarios["status"] == "met" and scenarios["checks"] == 40, profile)
    extra = 0 if thin else 600
    for corner, ce, feedback in (("slow", 200 + extra, 10), ("fast", 246 + extra, 7)):
        rows = scenarios["corners"][corner]["checks"]
        require(len(rows) == 20, corner)
        for end, pin, group, kind, slack in (
            ("saved", "EN", "input", "setup", ce),
            ("toggle", "D", "same_clock", "hold", feedback),
        ):
            value, = [row["slack_ps"] for row in rows if row["endpoint"] == end and row["pin"] == pin
                      and row["check"] == kind and row["path"]["class"] == group]
            require(int(value) == slack, (profile, corner, end, value, slack))
    return scenarios


def mixed_controls(exe):
    device = (HERE / "device.toml").read_bytes()
    pins = (HERE / "pins.json").read_bytes()
    source = (HERE / "mixed.xum").read_bytes()
    simulate(exe, source)
    _, package = invoke(exe, {"data/device.toml": device}, "device", "compile", "data", "--out", "out")

    def deliver(data, profile, error=None):
        return implement(exe, data, "mixed.xum", source, pins, "--opt", profile, "--seed", "1", error=error)

    images, faults, before = {}, {}, {}
    for family in ("area", "balanced", "timing"):
        for level in (1, 2, 3):
            profile = f"{family}-{level}"
            image, report = deliver(device, profile)
            before[profile] = check(image, report, profile)
            images[profile] = image.hex()
            faults[image.hex()] = fault_events(image[0])

    rerouted = {}
    for label, change in (("late", b"[3,945]"), ("unknown", b"{max=744}")):
        image, report = deliver(device.replace(b"[3,744]", change), "area-3")
        check(image, report, "area-3", forced=True)
        rerouted[label] = image.hex()

    rejected = {}
    for tag, old, new, reason in (
        ("feedback", b'prior="p"', b'prior="q"', "E_IMPLEMENT"),
        ("enable", b'from="en",to="ce"', b'from="d",to="ce"', "E_IMPLEMENT"),
        ("polarity", b'pin="gate",active_high=true', b'pin="gate",active_high=false', "E_IMPLEMENT"),
        ("priority", b'priority = "reset"', b'priority = "enable"', "priority"),
        ("clock", b'edge = "rising"', b'edge = "falling"', "E_IMPLEMENT"),
        ("hold", b"gate=5,", b"gate=21,", "negative slack -1 ps"),
        ("gap", b"[6,21]", b"{max=21}", "missing comb"),
    ):
        require(old in device, tag)
        deliver(device.replace(old, new), "timing-3", error=reason)
        rejected[tag] = reason

    restored = {}
    for profile in ("area-3", "timing-3"):
        image, report = deliver(package[PACK], profile)
        require(check(image, report, profile) == before[profile], "restored timing differs")
        restored[profile] = image.hex()
    return dict(images=images, faults=faults, rejected=rejected, rerouted=rerouted, restored=restored,
                checked_events=18, outputs=EXPECTED[1:], checks_per_image=40)
