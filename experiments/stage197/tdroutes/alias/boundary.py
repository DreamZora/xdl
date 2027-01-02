"""Do not extrapolate an interior identity across a reflected wire."""
from collections import Counter, defaultdict
from pathlib import Path
import json
import re

import alias
from frames import check
from tiles import split


def main():
    groups = alias.mentions()
    wanted = set()
    results = {}
    for group, files in groups.items():
        observations = []
        for f in files:
            for net in alias.wires(f.read_text()):
                for target, src in net.items():
                    x,y,name = split(target)
                    sx,sy,spelling = split(src)
                    if y == 0 and name == "n1beg0" and src == f"x{x}y0_n2end0":
                        observations.append(("turn",target,net))
                    elif sx == x and sy == 0 and y == 1 and re.fullmatch("n2mid[0-7]",spelling):
                        observations.append(("mid",target,net))
                    elif sx == x and sy == y == 1 and re.fullmatch("n2end[0-7]",spelling):
                        observations.append(("end",target,net))
                    else:
                        continue
                    wanted.add(target)
        results[group] = observations
    incoming = defaultdict(list)
    with Path("/full.dmp").open() as f:
        for line in f:
            src, colon, rest = line.partition(":")
            if colon and src.startswith("x") and ("y0_" in rest or "y1_" in rest):
                for dst in rest.split():
                    if dst in wanted:
                        incoming[dst].append(src)
    report = {}
    for group, records in results.items():
        summary = report[group] = Counter()
        for kind, target, net in records:
            sources = [n for n in incoming[target] if n in net]
            if len(sources) != 1:
                summary[kind+"_unresolved"] += 1
                continue
            x,y,_ = split(target)
            if kind == "turn":
                check(sources == [f"x{x}y1_s2beg0"], "turn location")
            summary[kind] += 1
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
