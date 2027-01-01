"""Use the stage 189 sample to test the Ti60 frequency limits, not chip placement."""
from copy import deepcopy
import json

from experiments.evidence_output import save_report
from experiments.stage194.targets.common import check
from experiments.through197.kits.models import CLOCK, PACK, implement, invoke, replay


def sample():
    # Preserve the synthetic chip name, its switch topology and all timing arcs.
    body = (CLOCK / "device.toml").read_text()
    header = "[scenarios.corners.slow]"
    prefix = body.split("outputs =", 1)[0].replace("min_reset_ps = 0", "min_reset_ps = 10000")
    limits = (CLOCK.parent / "post-divider.toml").read_text()
    counters = limits.replace("divide = 20,", "divide = 64,").replace('loss = "retain"', 'loss = "clear"')
    table = prefix + counters + "\n" + header + body.split(header, 1)[1]
    design = (CLOCK / "one.xum").read_text().replace("clock clk = 100MHz", "clock clk = 25MHz")
    pins = json.loads((CLOCK / "pins.json").read_text())

    def observation(t, *, present=True, reset=False, acquired=False):
        return dict(at_ps=t, source="1", present=present, enable=True, reset=reset,
                    acquired=acquired, expect_locked=acquired, expect_valid=acquired)

    pins["clock_plan"] = dict(references_hz={"1": 25_000_000}, events={"unit": [
        observation(0, reset=True), observation(10_000),
        observation(12_010_000, acquired=True), observation(13_000_000, present=False),
        observation(13_100_000), observation(25_100_000, acquired=True),
    ]})
    return table, design, pins


def exercise(exe, out):
    table, design, pins = sample()
    probe = out / "sample"
    probe.mkdir()
    save_report(probe / "device.toml", table)
    save_report(probe / "one.xum", design)
    save_report(probe / "pins.json", json.dumps(pins, indent=2) + "\n")

    def run(data, board, error=None):
        encoded = json.dumps(board, indent=2).encode() + b"\n"
        return implement(exe, data, "one.xum", design.encode(), encoded,
                         "--opt", "timing-2", error=error)

    source = table.encode()
    image, initial = run(source, pins)
    expected = initial["timing_analysis"]["scenarios"]
    check("test cell", [image.hex(), replay(image[0])], ["0f", [1, 1, 0, 1]])
    check("timing", [expected["status"], expected["checks"]], ["met", 12])
    controller = expected["network"]["controllers"]["unit"]
    ref = controller["sources"]["1"]
    check("counters", [ref["post_divide"], ref["feedback_divide"]], [2, 64])
    check("frequencies", [ref["pfd_hz"], ref["vco_hz"], ref["post_hz"], ref["outputs"]["tree"]["hz"]],
          ["25000000", "3200000000", "1600000000", "25000000"])
    levels = [False, False, True, False, False, True]
    for flag in ("locked", "valid"):
        check(flag, [event[flag] for event in controller["events"]], levels)

    rejected = {}
    for issue, index, patch, error in (
        ("short", 1, dict(at_ps=9999), "9999 ps: reset too short or reference unstable"),
        ("unstable", 1, dict(present=False), "10000 ps: reset too short or reference unstable"),
        ("during_reset", 0, dict(acquired=True), "0 ps: impossible lock acquisition"),
    ):
        wrong = deepcopy(pins)
        wrong["clock_plan"]["events"]["unit"][index].update(patch)
        rejected[issue] = run(source, wrong, error)
    rejected["hold"] = run(source.replace(b'loss = "clear"', b'loss = "retain"'), pins,
                           "13000000 ps: observed locked=Some(true), valid=false")
    rejected["low_vco"] = run(source.replace(b"divide = 2,", b"divide = 1,"), pins, "VCO 1600000000 Hz")
    _, packed = invoke(exe, {"data/device.toml": source}, "device", "compile", "data", "--out", "out")
    restored, report = run(packed[PACK], pins)
    check("restored image", restored.hex(), image.hex())
    check("restored scenarios", report["timing_analysis"]["scenarios"], expected)
    return dict(part="sample", counters=controller, checks=expected["checks"],
                image=image.hex(), rejected=rejected, restored=restored.hex())
