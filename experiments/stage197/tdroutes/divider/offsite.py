"""Identify repeatable long-line positions and proposed selector codes without the target stream."""
from collections import defaultdict
from pathlib import Path
import json
import sys

from frames import check, parse
import gaps
from inspect_routes import nets, key
import learn
from separate import window, extract
from tiles import split, tile
from pins import at

TAILS = (("a2","e2mid5"), ("e4","w2end4"), ("n2beg6","n6end6"), ("s2beg4","n6end4"),
         ("s6beg0","q0"), ("w2beg2","e6end2"), ("w2beg4","f0"), ("s2beg6","n6end6"), ("s6beg2","f6"))
HEADS = (("s6beg4","f0"), ("s6beg4","q4"), ("s6beg6","q2"), ("w6beg2","q2"))
KINDS = TAILS + HEADS


def settings(profiles):
    result = {}
    for dest,src in TAILS:
        check((0,0,src) not in profiles[dest], "known source")
        result[dest] = sorted(next(iter(profiles[dest].values())))
    return result


def targets():
    routes = dict(nets(Path("/divider.pnl").read_text()))
    dests = defaultdict(set)
    for items in routes.values():
        for a,b in items:
            dest, (dx,dy,src) = key(a,b)
            if (dest,src) in KINDS and dx == dy == 0:
                dests[dest].add(b)
    check(set(dests) == {d for d,_ in KINDS}, "target contacts")
    return dests


def read():
    profiles, locate = gaps.install()
    learn.extend(profiles)
    frozen = {d for options in profiles.values() for d in next(iter(options.values()))}
    check(len(frozen) == 1042, "original addresses")
    fixed = {p for pairs in json.loads(Path("/controls.json").read_text()).values() for p,_ in pairs}
    fixed.update(p for group in json.loads(Path("/constants.json").read_text()).values()
                 for val in group.values() for p in val["positions"])
    fixed.update(p for rows in json.loads(Path("/fields.json").read_text()).values() for p in rows)
    origin = locate("x1y56z0")[0]
    for z in (0,1):
        fixed.update(locate(f"x1y56z{z}"))
    previous = frozen | {p-origin for p in fixed}
    anchors = {(x,y):locate(f"x{x}y{y}z0")[0] for x in range(1,40) for y in range(1,71) if tile(x,y)}
    reserved = {base+d for d in previous for base in anchors.values()}
    # Most coordinates in the observation rectangle are equivalent via a
    # one-tile translation. Keep only those never used by a previous owner.
    _, order, _ = window(locate, profiles)
    allowed = [d for d in order if all(0 <= b+d < 4915136 and b+d not in reserved for b in anchors.values())]
    def fixed_offsets():
        from itertools import groupby
        blocks, positions = [], []
        for _, cluster in groupby(enumerate(sorted(allowed)), lambda item:item[1]-item[0]):
            run = [d for _,d in cluster]
            blocks.append((run[0],len(run)))
            positions.extend(reversed(run))
        return blocks, positions
    blocks, positions = fixed_offsets()
    excluded = targets()
    tails = settings(profiles)
    long = {d for d,_ in HEADS}
    archive = json.loads(Path("/cases.json").read_text())
    samples = defaultdict(list)
    history = {}
    report = {"files":len(archive), "candidates":len(positions)}
    for index, filename in enumerate(archive):
        text = Path("/history", filename).read_text()
        # Preserve all idle sites when a file contains no active long segment.
        raw = Path("/verified",str(index)).read_bytes()
        check(len(raw) == 1259*488, "payload length")
        observations = {}
        for net, pairs in nets(text):
            for src, dst in pairs:
                name, (dx,dy,driver) = key(src,dst)
                x,y,_ = split(dst)
                if not tile(x,y) or name not in excluded or dst in excluded[name]:
                    continue
                if name in long:
                    check((name,x,y) not in observations, "duplicate observation")
                    observations[name,x,y] = (dx,dy,driver)
                if not dx and not dy and (name,driver) in KINDS:
                    if name in tails:
                        values = [(raw[(anchors[x,y]+p)//8] >> (7-(anchors[x,y]+p)%8)) & 1 for p in tails[name]]
                        samples[name,driver].append((filename,dst,values))
        history[index] = observations, raw
    details = []
    heads = {}
    for name in sorted(long):
        groups = defaultdict(list)
        for index,(obs, raw) in history.items():
            for (owner,x,y), driver in obs.items():
                if owner == name:
                    groups[driver].append((index,x,y,extract(raw,anchors[x,y],blocks)))
        stable = (1<<len(positions))-1
        active = 0
        first = next(iter(groups.values()))[0][-1]
        for group in groups.values():
            for _,_,_,value in group:
                stable &= ~(value ^ group[0][3])
                active |= value ^ first
        mask = stable & active
        rows = [(n,p) for n,p in enumerate(positions) if mask & (1<<n)]
        idle = {}
        omit = {split(d)[:2] for d in excluded[name]}
        for _,p in rows:
            for index,(obs,raw) in history.items():
                for (x,y), base in anchors.items():
                    if (name,x,y) in obs or (x,y) in omit:
                        continue
                    val = (raw[(base+p)//8] >> (7-(base+p)%8)) & 1
                    if val != idle.setdefault(p,val):
                        idle[p] = None
                        break
                if idle[p] is None:
                    break
        rows = [(n,p) for n,p in rows if idle[p] is not None]
        heads[name] = dict(offsets=[p for _,p in rows], idle=[idle[p] for _,p in rows],
                           seen=[[key,[group[0][-1]>>n&1 for n,_ in rows]] for key,group in groups.items()])
        details.append(dict(width=len(rows), kinds=len(groups), total=sum(map(len,groups.values()))))
        for (dx,dy,driver), observations in groups.items():
            if not dx and not dy and (name,driver) in KINDS:
                for index,x,y,value in observations:
                    samples[name,driver].append((archive[index], f"x{x}y{y}_{name}", [value>>n&1 for n,_ in rows]))
    report["heads"] = details
    report["contacts"] = []
    private = []
    for name,driver in KINDS:
        group = samples[name,driver]
        codes = {tuple(v) for _,_,v in group}
        report["contacts"].append(dict(locations=len({d for _,d,_ in group}), records=len(group), codes=len(codes)))
        private.append([name,driver,group])
    with Path("/out/observations.json").open("x") as out:
        json.dump(dict(tails=tails,heads=heads,samples=private,excluded={k:sorted(v) for k,v in excluded.items()}),out)
    print(json.dumps(report,indent=2))


if __name__ == "__main__":
    if len(sys.argv) == 2:
        base = int(sys.argv[1])
        for i,case in enumerate(json.loads(Path("/cases.json").read_text())[base:base+60], base):
            raw = parse(Path("/registered",case).read_bytes(),case.split("/")[0])
            with Path("/verified",str(i)).open("xb") as out:
                out.write(b"".join(raw))
    else:
        read()
