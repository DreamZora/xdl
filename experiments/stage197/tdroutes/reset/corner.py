"""Freeze and independently test one specific long-line turn on the release trunk."""
from collections import Counter
from pathlib import Path
import json
import sys

from frames import check, parse
from pins import at
from trees import edges
import gaps
import learn


TURN = "x9y2.s6end3", "x9y2.w6beg3"


def measure(report):
    profiles, locate = gaps.install()
    learn.extend(profiles)
    is_key = sys.argv[1].startswith("key")
    if is_key:
        route = ("x16y13.w6end0", "x16y13.s2beg0")
        choices = profiles["s2beg0"]
        anchor = locate("x16y13z0")[0] + json.loads(Path("/alignment.json").read_bytes())["shift"]
    else:
        route = TURN
        choices = profiles["w6beg3"]
        anchor = locate("x9y2z0")[0]
    offsets = sorted(next(iter(choices.values())))
    candidate = Path("/turn.json")
    control = tuple(json.loads(candidate.read_bytes())) if candidate.exists() else None
    samples = Counter()
    identities = set()
    for plan in sorted(Path("/observations").glob("*/*.pnl")):
        text = plan.read_text()
        if route not in edges(text):
            continue
        name = plan.parent.name
        check(name in ("hand_blink", "yadan_blink") and not (name == "yadan_blink" and plan.stem.endswith("-1")),
              "included target")
        image = parse(plan.with_suffix(".bit").read_bytes(), name)
        bits = tuple(at(image, anchor+p) for p in offsets)
        if control is None:
            control = bits
        check(bits == control, "non-repeating turn")
        samples[name] += 1
        identities.add(plan.stem.split("-")[1])
    check(sum(samples.values()) >= 3 and len(identities) >= 2, "insufficient layouts")
    report.update(samples=samples, seeds=len(identities), bits=len(control), zero=not any(control),
                  aliases=sum(tuple(row[k] for k in offsets) == control for row in choices.values()))
    with Path("/out", "turn.json").open("x") as stream:
        json.dump(control, stream)
