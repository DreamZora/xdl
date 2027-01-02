"""Only the local TD comparison mounts the user's PNL or derived field positions."""
from pathlib import Path
import json
import re
import sys

from frames import check, parse
from pins import at, changes


SINGLE = {
    "fall": ("P23", "OUTSCLKMUX", "CLK", "INV"),
    "negative_enable": ("P23", "OUTCEMUX", "CE", "INV"),
    "negative_reset": ("P23", "OUTRSTMUX", "RST", "INV"),
    "sync": ("P23", "SRMODE", "ASYNC", "SYNC"),
    "preset": ("P23", "DO_REGSET", "RESET", "SET"),
    "drive4": ("P23", "DRIVE", "8", "4"),
    "drive12": ("P23", "DRIVE", "8", "12"),
    "fast": ("P23", "SLEWRATE", "SLOW", "FAST"),
    "pull_led": ("P23", "PULLMODE", "NONE", "PULLUP"),
    "float_clock": ("P34", "PULLMODE", "PULLUP", "NONE"),
    "schmitt_clock": ("P34", "HYSTERESIS", "OFF", "ON"),
    "float_key": ("P50", "PULLMODE", "PULLUP", "NONE"),
    "schmitt_key": ("P50", "HYSTERESIS", "OFF", "ON"),
}
TRAIN = {"base": (), **{name: (name,) for name in SINGLE}, "restore": ()}


def edit(text, selected):
    for item in selected:
        pad, key, old, new = SINGLE[item]
        marker = "\n\t\t\tLOCATION:"+pad+"\n"
        check(text.count(marker) == 1, "missing pad")
        start = text.rindex("\n\tinstance ", 0, text.index(marker))
        end = text.index("\n\t}", start)
        block = text[start:end]
        before = "\n\t\t\t"+key+":"+old+"\n"
        check("model iol;" in block and block.count(before) == 1, "original setting")
        block = block.replace(before, "\n\t\t\t"+key+":"+new+"\n")
        text = text[:start]+block+text[end:]
    return text


def request(cases):
    original = Path("/plan").read_text()
    adc = Path("/adc").read_bytes()
    for name, selected in cases.items():
        with Path("/samples", name+".pnl").open("x") as stream:
            stream.write(edit(original, selected))
        with Path("/samples", name+".adc").open("xb") as stream:
            stream.write(adc)
    return dict(cases=len(cases))


def body(text):
    return re.sub(r"phyID=\d+", "phyID", text[text.index("Pnl Version:"):])


def load(folder, original, selected):
    sample = json.loads((folder/"sample.json").read_bytes())
    check(sample["steps"][0]["exit_code"] == 0, "TD exit")
    log = (folder/"td.log").read_text(errors="replace")
    check(not re.search("warning:|error:", log, re.I), "TD diagnostics")
    check('start command "read_pnl ./original.pnl"' in log and
          'start command "read_adc ./original.adc"' in log and
          'start command "route' not in log, "batch commands")
    received = (folder/"td/check.pnl").read_text()
    check(body(received) == body(edit(original, selected)), "changed attribute or connection")
    return parse((folder/"td/design.bit").read_bytes(), "yadan_blink")


def train():
    original = Path("/plan").read_text()
    base = load(Path("/single/base"), original, ())
    check(base == parse(Path("/original.bit").read_bytes(), "yadan_blink"), "unmodified frame payload")
    stats = {}
    fields = {}
    for name, edits in TRAIN.items():
        try:
            data = load(Path("/single", name), original, edits)
        except (FileNotFoundError, ValueError) as exc:
            stats[name] = "missing sample" if isinstance(exc, FileNotFoundError) else str(exc)
            continue
        points = changes(data, base)
        stats[name] = len(points)
        if edits and points:
            fields[name] = [(p, at(base, p)) for p in sorted(points)]
    check(stats["restore"] == 0, "restore")
    overlap = {}
    for i, (a, rows) in enumerate(fields.items()):
        for b in list(fields)[i+1:]:
            common = set(rows).intersection(fields[b])
            if common:
                overlap[a+"/"+b] = len(common)
    with Path("/model/fields.json").open("x") as dst:
        json.dump(fields, dst)
    return dict(single=stats, shared_positions=overlap, distinct=len(set().union(*map(set, fields.values()))))


if __name__ == "__main__":
    action = sys.argv[1]
    if action == "request":
        result = request(TRAIN)
    elif action == "combinations":
        from selection import ALL
        result = request(ALL)
    elif action == "train":
        result = train()
    else:
        raise ValueError(action)
    print(json.dumps(result, indent=2))
