"""Build a routing history indexed by target type and source without the held-out file."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys

import gaps
from frames import check, parse
from inspect_routes import nets, key
import learn
from tiles import split, tile


def index(cases):
    profiles, locate = gaps.install()
    learn.extend(profiles)
    check(len(json.loads(Path("/extended.json").read_bytes())) == 323, "prior review cohort")
    positions = {name:sorted(next(iter(codes.values()))) for name,codes in profiles.items()}
    check(sum(map(len, positions.values())) == 1042, "original selector count")
    counts = Counter()
    rows = defaultdict(list)
    for i, name in enumerate(cases):
        image = Path("/out",f"{i}.bin").read_bytes()
        check(len(image) == 1259*488, "image length")
        seen = set()
        for network, packet in nets(Path("/history",name).read_text()):
            for src, dst in packet:
                x,y,owner = split(dst)
                if owner not in positions or not tile(x,y):
                    continue
                check(dst not in seen, "two drivers")
                seen.add(dst)
                _, code = key(src,dst)
                base = locate(f"x{x}y{y}z0")[0]
                bits = [(image[(base+p)//8] >> (7-(base+p)%8)) & 1 for p in positions[owner]]
                before = profiles[owner].get(code)
                if before is not None:
                    check(bits == [before[p] for p in positions[owner]], "changed prior selection")
                    counts["held"] += 1
                else:
                    counts["unknown"] += 1
                rows[owner].append([code, i, network, dst, bits])
    with Path("/out/index.json").open("x") as out:
        json.dump(dict(cases=cases, positions=positions, rows=rows),out)
    print(json.dumps(dict(layouts=len(cases),contacts=counts), indent=2))


if __name__ == "__main__":
    names = json.loads(Path("/cases.json").read_bytes())
    check(len(names) == len(set(names)) == 233 and "yadan_monitor/timing-23" not in names, "target overlap")
    if sys.argv[1] == "index":
        index(names)
    else:
        start = int(sys.argv[1])
        for i, case in enumerate(names[start:start+50], start):
            image = parse(Path("/images",case).read_bytes(), case.split("/")[0])
            with Path("/out",f"{i}.bin").open("xb") as f:
                f.write(b"".join(image))
