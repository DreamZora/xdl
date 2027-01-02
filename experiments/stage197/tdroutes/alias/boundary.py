"""Cross-check physical predecessors for a peer's edge case."""
from pathlib import Path
from collections import Counter
import alias
from frames import check
from tiles import split
import conductors
import json


def main():
    groups = alias.mentions()
    wanted = set()
    results = {}
    for k, files in groups.items():
        observations = []
        for f in files:
            for net in alias.wires(f.read_text()):
                for target, src in net.items():
                    x,y,name = split(target)
                    if y == 0 and name == "n1beg0" and src == f"x{x}y0_n2end0":
                        observations.append((target,src,net))
                        wanted.add(target)
        results[k] = observations
    from collections import defaultdict
    incoming = defaultdict(list)
    with Path("/full.dmp").open() as f:
        for line in f:
            src, colon, rest = line.partition(":")
            if colon and src.startswith("x") and "y0_n1beg0" in rest:
                for dst in rest.split():
                    if dst in wanted:
                        incoming[dst].append(src)
    for k, records in results.items():
        selected = []
        for target,src,net in records:
            selected.append([target,[n for n in incoming[target] if n in net]])
        print(k, selected)


if __name__ == "__main__":
    main()
