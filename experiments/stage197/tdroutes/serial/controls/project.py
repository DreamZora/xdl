"""Project every directed control choice before exposing the target transfer."""
from collections import Counter, defaultdict
from pathlib import Path
import json
import re

from coverage import records
from fit import bits, geometry, fields
from frames import check
from measure import read, terminals
import gaps
import learn
from readback import reject
from tiles import split


def key(dst, alias):
    x, y, name = split(dst)
    a, b, local = split(alias)
    return name, (a-x, b-y, local)


def cases():
    ledger = json.loads(Path("/ledger.json").read_text())
    rows = ledger["rows"]
    check(ledger["target"] == "yadan_monitor/timing-23" and len(rows)==460, "ledger identity")
    check(Counter(row["kind"] for row in rows if row["kind"] in ("enable","reset"))
          == {"enable":20,"reset":46} and sum(row["group"]=="ground" for row in rows)==1,
          "control census")
    todo = {}
    for row in rows:
        for step in row["steps"]:
            if step["owner"] == "control":
                pair = step["src"], step["alias"]
                check(todo.setdefault(step["dst"], pair) == pair, "conflicting driver")
    check(len(todo)==37, "assignment")
    return todo


def graph(todo):
    incoming = defaultdict(list)
    with Path("/full.dmp").open() as stream:
        for line in stream:
            src, sep, tail = line.partition(":")
            if sep and src.startswith("x"):
                for dst in tail.split():
                    if dst in todo or "_ce_s" in dst:
                        incoming[dst].append(src)
    return incoming


def predecessor(dst, spelling):
    """Translate midpoint and terminal taps to their launch conductor."""
    x, y, name = split(dst)
    a, b, local = spelling
    tap = re.fullmatch(r"([news])([126])(mid|end)(\d+)", local)
    if tap:
        direction, length, kind, lane = tap.groups()
        distance = int(length) if kind=="end" else int(length)//2
        dx, dy = dict(n=(0,1),e=(1,0),w=(-1,0),s=(0,-1))[direction]
        x, y = x+a-distance*dx, y+b-distance*dy
        if x>40:
            # The right-edge return is not a conductor at x>40.
            if (a,b,direction,length,kind)==(0,0,"w","6","end") and name=="e2beg2":
                return f"x{81-x}y{y}_e6beg{lane}"
            return None
        return f"x{x}y{y}_{direction}{length}beg{lane}"
    if local == "gnd":
        local = "hard_gnd"
    return f"x{x+a}y{y+b}_{local}"


def collect(todo, grid):
    wanted = {split(dst)[2] for dst in todo}
    samples = json.loads(Path("/samples.json").read_text())
    check([c for c,_ in samples] == json.loads(Path("/cases.json").read_text()), "frame order")
    check(len({case for case,_ in samples})==233 and
          Counter(batch for _,batch in samples)=={"study":54,"fit":108,"review":71}, "cohorts")
    archive = []
    obs = defaultdict(lambda: defaultdict(list))
    for i,(case, group) in enumerate(samples):
        raw = Path("/images",str(i)).read_bytes()
        check(len(raw)==1259*488, "transfer size")
        archive.append(raw)
        count = Counter()
        for x,y,name,src in records(case, count):
            if name in wanted:
                check((x,y) in grid, "outside logic grid")
                obs[name][src].append((i,(x,y)))
        check(count["multiple"]==0, "multiple drivers")
    return obs, archive


def controls(profiles, locate, todo, incoming, report):
    grid, blocks, order = geometry(locate, profiles)
    obs, archive = collect(todo, grid)
    model = {}
    extra = set()
    taps = Counter()
    for name, inputs in sorted(obs.items()):
        if name.startswith("ce_s"):
            check(list(inputs)==[(0,0,"ce"+name[-1])], "alternate CE endpoint")
            for src, rows in inputs.items():
                for i,(x,y) in rows:
                    dst = f"x{x}y{y}_{name}"
                    check(incoming[dst]==[predecessor(dst,src)], "non-unique CE tap")
                    taps["review" if i>=162 else "calibration"]+=1
            continue
        old = profiles.get(name, {})
        prior = sorted(next(iter(old.values()),{}))
        added = fields(grid,blocks,order,inputs,archive,162) if name.startswith(("mi","ce","n6")) else {}
        positions = sorted(set(prior)|added.keys())
        placements = {base+d for d in added for base in grid.values()}
        check(extra.isdisjoint(placements) and len(placements)==len(grid)*len(added), "selector overlap")
        extra.update(placements)
        levels = {}
        for src, rows in inputs.items():
            for i,xy in rows:
                value = bits(archive[i],grid[xy],positions)
                check(levels.setdefault(src,value)==value, "varied code")
                if src in old:
                    check(bits(archive[i],grid[xy],prior)==tuple(old[src][p] for p in prior), "changed prior")
        for src in old.keys()-levels.keys():
            check(not added, "incomplete prior candidate")
            levels[src] = tuple(old[src][p] for p in positions)
        model[name] = positions, levels
    report.update(known_grid=len(grid), new_offsets=len(extra)//len(grid), observed_taps=taps)
    return model, obs, archive


def choose(dst, src, alias, incoming, model, grid, obs):
    name, requested = key(dst, alias)
    check(incoming.count(src)==1, "arc count")
    check(predecessor(dst, requested)==src, "wrong predecessor")
    if name.startswith("ce_s"):
        check(incoming==[src], "ambiguous fixed link")
        return dict(src=src, fixed=True)
    offsets, levels = model[name]
    matches = {k for k in levels if predecessor(dst,k)==src}
    values = {levels[k] for k in matches}
    check(len(values)==1, "inconsistent source")
    value, = values
    check(any(value), "zero choice")
    peers = {k for k,code in levels.items() if code==value}
    live = {predecessor(dst,k) for k in peers}
    check([w for w in incoming if w in live]==[src], "ambiguous source")
    check(requested in levels and requested in matches, "unobserved source")
    rows = [row for k in matches for row in obs[name][k]]
    check(len({xy for _,xy in rows})>=3 and len({i for i,_ in rows})>=2, "single site")
    check(any(type(i)==int and i<162 for i,_ in rows), "no training observation")
    base = grid[split(dst)[:2]]
    positions = [base+p for p in offsets]
    # Keep all alternate spellings. At the selected code, only
    # equal taps and unreachable launches may collapse to the same input.
    codes = [code for k,code in sorted(levels.items()) if k not in peers] + [value]
    return dict(src=src, writes=list(zip(positions,value,strict=True)), positions=positions, codes=codes)


def faults(todo, incoming, model, grid, obs, links):
    tests = Counter()
    for dst, (src, alias) in todo.items():
        observed = incoming[dst]
        params = model, grid, obs
        tests[reject("arc count", choose, dst, src, alias, observed+[src], *params)] += 1
        if dst.endswith(("ce_s0","ce_s1","ce_s2","ce_s3")):
            tests[reject("ambiguous fixed link", choose, dst, src, alias,
                         observed+["unrelated"], *params)] += 1
        else:
            other = next(w for w in observed if w!=src)
            tests[reject("wrong predecessor", choose, dst, other, alias, observed, *params)] += 1
            name, _ = key(dst,alias)
            offsets, levels = model[name]
            code = tuple(v for _,v in links[dst]["writes"])
            replacement = next(k for k in levels if predecessor(dst,k) in observed
                               and predecessor(dst,k)!=src)
            wrong = model | {name:(offsets, levels | {replacement:code})}
            tests[reject("ambiguous source", choose, dst, src, alias,
                         observed, wrong, grid, obs)] += 1
        check(links[dst] == choose(dst, src, alias, observed[::-1], *params), "failed rollback")
    return tests


def trials(model, obs, archive, locate):
    import trials as edits
    from inspect_routes import nets
    samples = json.loads(Path("/cases.json").read_text())
    tests = json.loads(Path("/requested/checks.json").read_text())
    check(set(tests)=={"tap0","tap1","tap2","bend17","bend18"}, "trial set")
    counts = Counter()
    restored = {}
    for label, (case,net,dst,restore) in tests.items():
        text = Path("/plans",case).read_text()
        packets = dict(nets(text))
        predicted = edits.bend(text,packets,int(label[4:])) if label.startswith("bend") else edits.midpoint(text,packets)
        original = samples.index(case)
        if case not in restored:
            reference, payload = read(restore,"yadan_monitor")
            check(reference==packets and b"".join(payload)==archive[original], "restoration")
            restored[case] = restore
        alternate, frames = read(label,"yadan_monitor")
        check(alternate.keys()==packets.keys() and [n for n in packets if packets[n]!=alternate[n]]==[net]
              and terminals(alternate[net])==terminals(packets[net]), "changed terminals")
        check(predicted==(net,alternate[net],dst), "wrong trial")
        body = b"".join(frames)
        check((body==archive[original])==label.startswith("tap"), "unexpected frame delta")
        alias, = [a for a,b in alternate[net] if b==dst]
        name, source = key(dst,alias)
        x,y,_ = split(dst)
        offsets, levels = model[name]
        base = locate(f"x{x}y{y}z0")[0]
        code = bits(body,base,offsets)
        previous = {v for k,v in levels.items() if predecessor(dst,k)==predecessor(dst,source)}
        check(previous=={code}, "wrong code at alternate site")
        levels[source] = code
        obs[name][source].append((label,(x,y)))
        counts["midpoint" if label.startswith("tap") else "foldback"] += 1
    return dict(counts, restored=len(restored))


def main():
    profiles, locate = gaps.install()
    learn.extend(profiles)
    todo = cases()
    incoming = graph(todo)
    report = {}
    model, obs, archive = controls(profiles,locate,todo,incoming,report)
    report["reencode"] = trials(model,obs,archive,locate)
    grid = {split(dst)[:2]:locate(dst.split("_")[0]+"z0")[0] for dst in todo}
    links = {}
    for dst,(src,alias) in sorted(todo.items()):
        links[dst] = choose(dst,src,alias,incoming[dst],model,grid,obs)
    report["rejected"] = faults(todo, incoming, model, grid, obs, links)
    report.update(links=len(links), fixed=sum("fixed" in v for v in links.values()),
                  positions=sum(len(link.get("writes",[])) for link in links.values()))
    with Path("/out/links.json").open("x") as out:
        json.dump(dict(links=links),out)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
