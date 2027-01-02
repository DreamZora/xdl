"""Use only the physical byte to choose the capture edge in the one-register model."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage133bind.sandbox import isolate
from experiments.stage175.native.verify import require
from experiments.through197.kits.models import CLOCK, PACK, implement, invoke


HERE = Path(__file__).resolve().parent
LEVELS = [(0, 0), (1, 1), (1, 0), (0, 0), (0, 1), (1, 1), (0, 1), (1, 0), (1, 1), (0, 0)]
EXPECTED = {
    "rising": ("?111111000", (9869, 38, 4838, 4997, 4982, 4952), (9885, 41, 4874, 4985, 4977, 4967)),
    "falling": ("???0001110", (4879, 5028, 9828, 7, 4982, 4952), (4903, 5023, 9856, 3, 4995, 4949)),
}
PROFILES = tuple(f"{goal}-{level}" for goal in ("area", "balanced", "timing") for level in range(1, 4))


def replay(byte):
    selected = 0 if byte & 16 else 1
    previous = None
    q = "?"
    trace = ""
    for clk, d in LEVELS:
        if previous is not None and clk != previous and clk == selected and byte & 1 and byte & 8:
            q = str(d) if byte & 2 else "?"
        trace += q if byte & 4 else "?"
        previous = clk
    return trace


def simulate(exe, source, trace):
    events = [dict(inputs=dict(clk=clk, d=d), expect=dict(q=None if q == "?" else int(q)))
              for (clk, d), q in zip(LEVELS, trace, strict=True)]
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "one.xum").write_bytes(source)
        run = subprocess.run([*isolate(exe, root), "/xumi", "one.xum", "--events", "-"],
                             capture_output=True, text=True, timeout=60,
                             input="".join(json.dumps(row) + "\n" for row in events))
    require(run.returncode == 0, run.stderr)
    samples = list(map(json.loads, run.stdout.splitlines()))
    summary = samples.pop()
    require(summary == dict(engine="interpreter", events=10, checked=10, status="ok"), summary)
    for sample, event in zip(samples, events, strict=True):
        require(sample["after"] == event["expect"], sample)


def audit(report, edge):
    rising = edge == "rising"
    require(report["resources"] == {"clock": 1, "input": 1, "output": 1,
                                    "dff" if rising else "dff_falling": 1}, report["resources"])
    models = report["timing_analysis"]["scenarios"]
    require(models["checks"] == 12 and models["status"] == "met", models)
    require(not models["network"]["controllers"]["unit"]["events"][1]["valid"], "stopped reference")
    keys = ("sampled.setup", "sampled.hold", "q.setup", "q.hold", "sampled.pulse_high", "sampled.pulse_low")
    margins = {}
    for corner, expected in zip(("slow", "fast"), EXPECTED[edge][1:], strict=True):
        rows = models["corners"][corner]["checks"]
        actual = {f"{row['endpoint']}.{row['check']}": int(row["slack_ps"]) for row in rows}
        require(len(rows) == 6 and actual == dict(zip(keys, expected, strict=True)), (corner, actual))
        for row in rows:
            if row["check"] in ("setup", "hold"):
                want = (True, rising) if row["endpoint"] == "sampled" else (rising, False)
                require((row["launch_rising"], row["capture_rising"]) == want, row)
        margins[corner] = actual
    return margins


def edges(exe):
    data = (HERE / "device.toml").read_bytes()
    pins = (CLOCK / "pins.json").read_bytes()
    sources = dict(rising=(CLOCK / "one.xum").read_bytes(), falling=(HERE / "one.xum").read_bytes())
    _, pack = invoke(exe, {"data/device.toml": data}, "device", "compile", "data", "--out", "out")
    outcomes = {}
    delivered = 0
    for edge, source in sources.items():
        trace = EXPECTED[edge][0]
        simulate(exe, source, trace)
        expected = b"\x0f" if edge == "rising" else b"\x1f"
        reference = None
        for profile in PROFILES:
            for device in (data, pack[PACK]):
                image, report = implement(exe, device, "one.xum", source, pins, "--opt", profile)
                require(report["optimization"]["opt"] == profile and image == expected, (edge, profile, image))
                require(replay(image[0]) == trace, image)
                margins = audit(report, edge)
                delivered += 1
                if reference is None:
                    reference = margins
                require(margins == reference, profile)
        require(all(replay(image[0] ^ (1 << bit)) != trace for bit in range(5)), "silent selector fault")
        outcomes[edge] = dict(image=image.hex(), trace=trace, slack_ps=reference, profiles=PROFILES)

    fall = sources["falling"]
    failures = {}
    for label, fault, reason in (
        ("both", data.replace(b'edge = "falling"', b'edge = "both"'), "edge"),
        ("selector", data.replace(b"bit = 4, value = false", b"bit = 4, value = true"),
         "no distinguishing selector"),
        ("missing", (CLOCK / "device.toml").read_bytes(), "E_IMPLEMENT"),
    ):
        failures[label] = implement(exe, fault, "one.xum", fall, pins, error=reason)

    for label, fault, expected in (
        ("fast_hold", data.replace(b"[19, 21]", b"[1, 3]"), -15),
        ("slow_setup", data.replace(b"[4, 9]", b"[4, 9838]"), -1),
    ):
        log = implement(exe, fault, "one.xum", fall, pins, "--opt", "timing-3", error="no eligible candidate")
        require(f"negative slack {expected} ps" in log, log)
        failures[label] = dict(rejected_ps=expected)
    image, report = implement(exe, data, "one.xum", fall, pins, "--opt", "timing-3")
    require(image == b"\x1f" and audit(report, "falling") == outcomes["falling"]["slack_ps"], "restore")
    return dict(controls=outcomes, rejected=failures, delivered=delivered, restored=image.hex())
