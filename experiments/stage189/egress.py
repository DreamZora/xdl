"""Public inclusive-pad contract; values fixed before implementation in egress.md."""
from experiments.stage175.native.verify import require
from experiments.through197.kits.models import CLOCK, PACK, implement, invoke


def egress(exe):
    fixture = (CLOCK / "device.toml").read_bytes()
    design = (CLOCK / "one.xum").read_bytes()
    pins = (CLOCK / "pins.json").read_bytes()
    claim = b'transmit.comb.sense.PAD = {included_in_tcq = "store"}'
    routed = fixture.replace(b"transmit.comb.sense.PAD = [4, 9]", claim).replace(
        b"transmit.comb.sense.PAD = [2, 4]", claim)
    direct = routed.replace(b'sense = "out"', b'sense = "stored"')

    def observe(data, source=design, *flags):
        image, report = implement(exe, data, "one.xum", source, pins, *flags)
        require(image == (b"\x0f" if data == routed else b"\x0b"), image)
        return report["timing_analysis"]["scenarios"]

    baseline = observe(direct)
    require(baseline["status"] == "met" and baseline["checks"] == 12, baseline)
    endpoints = ("sampled.setup", "sampled.hold", "q.setup", "q.hold",
                 "sampled.pulse_high", "sampled.pulse_low")
    margins = {}
    for corner, expected, bounds in (("slow", (9869, 38, 4857, 4990, 4982, 4952), (5, 25)),
                                     ("fast", (9885, 41, 4882, 4982, 4977, 4967), (2, 10))):
        rows = baseline["corners"][corner]["checks"]
        actual = {f"{r['endpoint']}.{r['check']}": int(r["slack_ps"]) for r in rows}
        require(len(rows) == 6 and actual == dict(zip(endpoints, expected)), rows)
        margins[corner] = actual
        for row in rows:
            if row["endpoint"] != "q":
                continue
            path = row["path"]
            launch, pad = path["arcs"]
            owner = dict(mode="store", cell=path["from"], pin="state")
            require(launch["kind"] == "tcq" and launch["cell"] == path["from"]
                    and launch["delay_ps"] == bounds[row["check"] == "setup"]
                    and pad["kind"] == "comb" and pad["to"] == "PAD"
                    and pad["delay_ps"] == 0 and pad["included_in_tcq"] == owner, row)

    partial = direct.replace(b"store.tcq.state = [5, 25]", b"store.tcq.state = {max = 25}")
    gap = observe(partial)
    require(gap["missing"] == 1 and gap["corners"]["fast"] == baseline["corners"]["fast"], gap)
    for row in gap["corners"]["slow"]["checks"]:
        if row["endpoint"] == "q" and row["check"] == "hold":
            require("missing tcq" in row["missing"] and "missing comb" in row["missing"]
                    and all(a["delay_ps"] is None and "included_in_tcq" not in a
                            for a in row["path"]["arcs"]), row)
        else:
            require(row in baseline["corners"]["slow"]["checks"], row)

    no_budget = b"\n".join(line for line in design.splitlines() if b"output q relative" not in line)
    for report, reason in ((observe(routed), "missing comb"),
                           (observe(direct.replace(claim, b"")), "missing comb"),
                           (observe(direct, no_budget), "unconstrained output")):
        require(report["status"] == "incomplete" and report["missing"] == 4, report)
        for corner in report["corners"].values():
            for row in corner["checks"]:
                if row["endpoint"] == "q":
                    require(reason in row["missing"] and row["slack_ps"] is None, row)

    opt = ("--opt", "timing-2")
    implement(exe, routed, "one.xum", design, pins, *opt, error="missing comb")
    _, files = invoke(exe, {"data/device.toml": direct}, "device", "compile",
                      "data", "--out", "out")
    recovered = observe(files[PACK], design, *opt)
    require(recovered == baseline, recovered)
    return dict(image="0b", margins_ps=margins, missing_side=gap["missing"])
