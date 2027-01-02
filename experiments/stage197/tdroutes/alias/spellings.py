"""Make controlled textual variants of the user netlist, never a programming file."""
from pathlib import Path
import json
import sys

from frames import check, parse
from pins import changes

# Relative spelling pairs and endpoints in a *self-authored* test fixture.
SOURCES = {
    "south6": ("x3y1.s2end6", "x3y2.s2mid6", "x3y1.n1beg3"),
    "south2": ("x2y1.s2end2", "x2y2.s2mid2", "x2y1.n1beg2"),
    "north": ("x2y2.n2end4", "x2y1.n2mid4", "x2y2.local1"),
    "return": ("x3y1.n2end4", "x3y0.n2mid4", "x3y1.local1"),
}
CASES = {"base": (), **{k: (k,) for k in SOURCES}, "both": tuple(SOURCES), "restore": ()}


def variant(text, keys):
    for key in keys:
        original, new, destination = SOURCES[key]
        suffix = ","+destination+";"
        check(text.count(original+suffix) == 1 and new+suffix not in text, "source")
        text = text.replace(original+suffix, new+suffix)
    return text


def body(text):
    return text[text.index("Pnl Version:"):]


def main():
    original = Path("/divider.pnl").read_text()
    result = {}
    if sys.argv[1] == "inputs":
        for name, keys in CASES.items():
            pnl = Path("/private", name+".pnl")
            with pnl.open("x") as f:
                f.write(variant(original, keys))
            with pnl.with_suffix(".adc").open("xb") as f:
                f.write(Path("/pins.adc").read_bytes())
            result[name] = len(keys)
    else:
        observed = parse(Path("/original.bit").read_bytes(), "yadan_blink")
        for name, keys in CASES.items():
            folder = Path("/vendor", "td-"+name, "design")
            data = json.loads((folder/"sample.json").read_bytes())
            log = (folder/"td.log").read_text(errors="replace").lower()
            record = result[name] = dict(exit=data["steps"][0]["exit_code"],
                                         errors=log.count("error:"), warnings=log.count("warning:"))
            if not record["exit"]:
                plan = (folder/"td/check.pnl").read_text()
                changed = changes(parse((folder/"td/design.bit").read_bytes(), "yadan_blink"), observed)
                record.update(original=body(plan) == body(original), modified=body(plan) == body(variant(original,keys)),
                              changed=len(changed))
        for key in ("base", "restore"):
            check(result[key] == dict(exit=0, errors=0, warnings=0, original=True, modified=True, changed=0),
                  "baseline or restoration")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
