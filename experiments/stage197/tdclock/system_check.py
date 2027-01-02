"""Compare complete system PNL, physical clocks, placements and frame contents."""
import json
from pathlib import Path
import re

from frames import check, parse
from pins import changes
from same import body
from trees import endpoints, connect, track


def counts(log):
    result, = re.findall(r"Init pips completely, net num: (\d+), pip num: (\d+)", log)
    return tuple(map(int, result))


def inspect(design):
    text = Path("/plans", design).read_text()
    pins = Path("/pins", design).read_bytes()
    check(pins and b"P34" in pins, "original ADC")
    rows, terms, _ = endpoints(text, True)
    paths = connect(rows, terms)
    check(all(track(p) == "3" for p in paths.values()), "unexpected clock")
    pads = [t for t in terms if ".pad[" in t]
    taps = {p[-3] for t, p in paths.items() if t not in pads}
    info = dict(endpoints=len(terms), taps=len(taps), connections=len(rows), pad_clocks=len(pads))
    check(len(pads) == 1, "registered output")
    if design == "yadan_blink":
        check((len(terms), len(taps)) == (15, 9), "clock count")
        check(taps == {"x15y8.clk0", "x2y3.clk0", "x2y3.clk1", "x2y2.clk0", "x2y2.clk1",
                       "x3y3.clk0", "x3y2.clk0", "x3y1.clk0", "x3y1.clk1"}, "tap census")
    if Path("/inputs").exists():
        for suffix, data in ((".pnl", text.encode()), (".adc", pins)):
            with Path("/inputs", design+suffix).open("xb") as stream:
                stream.write(data)
        return info
    root = Path("/reload", design)
    result = json.loads((root/"sample.json").read_bytes())["steps"][0]
    log = (root/"td.log").read_text(errors="replace")
    check(result["exit_code"] == 0 and "read_adc ./original.adc" in log, "command")
    after = (root/"td/check.pnl").read_text()
    actual, outputs, _ = endpoints(after, True)
    base = parse(Path("/images", design).read_bytes(), design)
    loaded = parse((root/"td/design.bit").read_bytes(), design)
    flags = dict(clean=not re.search("error:|warning:", log, re.I),
                 pnl=body(text) == body(after), clocks=terms == outputs and connect(actual, outputs) == paths,
                 counts=counts(Path("/logs", design).read_text(errors="replace")) == counts(log),
                 frames=base == loaded)
    return dict(info, checks=flags, passed=all(flags.values()), changed=len(changes(base, loaded)))


if __name__ == "__main__":
    report = {}
    try:
        for name in ("yadan_blink", "hand_blink", "yadan_monitor"):
            report[name] = inspect(name)
        if Path("/reload").exists():
            check(all(record["passed"] for record in report.values()), "system reload")
    finally:
        print(json.dumps(report))
