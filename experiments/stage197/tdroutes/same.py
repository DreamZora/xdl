"""Use observed conductor spellings only in the independent TD comparison."""
from pathlib import Path
import re

from audit import BASE, RESERVED
from frames import check
import pins
from readback import reject


def route_span(text, pin):
    net = text.index("\n\tnet "+pin+"_dup_1\n")
    marker = "\n\t\troute\n\t\t{\n"
    start = text.index(marker, net) + len(marker)
    return start, text.index("\n\t\t}", start)


def replace_routes(name, order, decoded, train, wires):
    root = Path("/edit") if name.startswith("edit-") or name == "restore" else (
        Path("/held") if order in RESERVED else Path("/train"))
    case = root / ("restore" if name == "restore" else order)
    text = (case / "td/design.pnl").read_text()
    for pin in "abcd":
        observed = []
        for key, sample in train.items():
            route = tuple(wires[dst] for _, dst in sample.routes[pin][:-1])
            if route == decoded[pin]:
                source = (Path("/train") / key / "td/design.pnl").read_text()
                begin, end = route_span(source, pin)
                observed.append(source[begin:end])
        check(len(set(observed)) == 1, "unobserved or ambiguous physical route")
        begin, end = route_span(text, pin)
        text = text[:begin] + observed[0] + text[end:]
    if Path("/export").exists():
        for ext, value in ((".pnl", text), (".adc", (case / "truth.adc").read_text())):
            with (Path("/export") / (name+ext)).open("x") as f:
                f.write(value)
    return text


def body(text):
    return re.sub(r"phyID=\d+", "phyID", text[text.index("Pnl Version:"):]).replace(
        "16'B", "16'b").replace("MACRO:ELEMENT", "MACRO:element")


def equivalent(a, b):
    check(body(a) == body(b), "TD changed a connection or property")


def same_delta(native, vendor):
    check(native == vendor, "route differential")


def audit(name, text, data, base, reference):
    root = Path("/reencoded") / name
    log = (root / "td.log").read_text(errors="replace")
    check("ERROR:" not in log and "WARNING:" not in log and "Warning:" not in log,
          "reload diagnostics")
    check('start command "read_pnl ./original.pnl"' in log
          and 'start command "read_adc ./original.adc"' in log
          and 'start command "route' not in log, "reload commands")
    count, = re.findall(r"Init pips completely, net num: 6, pip num: (\d+)", log)
    check(int(count) + 13 == len(re.findall(r"^\s*x[^,\s]+,[^;\s]+;$", text, re.M)),
          "route pair count")
    exported = (root / "td/check.pnl").read_text()
    equivalent(exported, text)
    raw = (root / "td/design.bit").read_bytes()
    vendor = pins.payload(raw)
    expected = pins.changes(vendor, base.data)
    actual = pins.changes(data, reference)
    if name == BASE:
        prior = (Path("/train") / BASE / "td/design.bit").read_bytes()
        check(prior.split(b"\n\n", 1)[1] == raw.split(b"\n\n", 1)[1], "original transfer")
        start, stop = route_span(text, "a")
        bad = text[:start] + text[stop:]
        reject("TD changed a connection or property", equivalent, exported, bad)
        reject("route differential", same_delta, actual ^ {0}, expected)
    return dict(equal=expected == actual, difference_bits=len(expected ^ actual),
                changed_bits=len(expected), pips=int(count))
