"""Propose equal-terminal alternatives only at off-site placements."""
from collections import defaultdict, deque, Counter
from pathlib import Path
import json
import re
from functools import cache

from frames import check
from inspect_routes import nets
from tiles import split, tile


def target(src, name, wire):
    x,y,label = split(src)
    a,b,_ = split(wire)
    dx,dy = x-a,y-b
    if name in {"n6end6", "n6end4", "e6end2"}:
        return (label == {"n":"s","e":"w"}[name[0]]+"6beg"+name[-1]
                and (dx,dy) == ((0,2*y-5) if name[0] == "n" else (2*x-5,0)))
    if name == "w2end4":
        return label == "w2beg4" and (dx,dy) == (2,0)
    if name == "e2mid5":
        return label == "e2beg5" and (dx,dy) == (-1,0)
    return name == label and dx == dy == 0


@cache
def exit_name(src, dst):
    x,y,label = split(src)
    a,b,_ = split(dst)
    if (x,y) == (a,b):
        return src
    match = re.fullmatch(r"([nesw])([12])beg(\d+)", label)
    if not match:
        return None
    direction, length, channel = match.groups()
    dx,dy = {"n":(0,1),"s":(0,-1),"e":(1,0),"w":(-1,0)}[direction]
    for step in range(1,int(length)+1):
        if (x+dx*step,y+dy*step) == (a,b):
            local = "end" if step == int(length) else "mid"
            return f"x{a}y{b}_{direction}{length}{local}{channel}"


def fabric():
    graph = {}
    incoming = defaultdict(list)
    with Path("/full.dmp").open() as stream:
        for line in stream:
            src, _, rest = line.partition(":")
            if not src.startswith("x"):
                continue
            x,y,label = split(src)
            if not tile(x,y) or y > 38 or not re.fullmatch(r"([qf]\d|fx\d|[nesw][126]beg\d+|local\d+)",label):
                continue
            graph[src] = []
            for dst, count in Counter(rest.split()).items():
                if count == 1 and tile(*split(dst)[:2]):
                    graph[src].append(dst)
                    incoming[dst].append(src)
    return graph, incoming


def path(graph, start, targets, forbidden, limit):
    frontier = deque([(start,[])])
    seen = set(forbidden)
    seen.add(start)
    while frontier:
        src, trail = frontier.popleft()
        if len(trail) == limit:
            continue
        for dst in graph.get(src, ()):
            local = exit_name(src,dst)
            if not local or dst in seen and dst not in targets:
                continue
            candidate = trail+[(local,dst)]
            if dst in targets:
                return candidate
            seen.add(dst)
            frontier.append((dst,candidate))


def emit(text, adc, net, pairs, label):
    pos = text.index("\n\tnet "+net+"\n")
    marker = "\n\t\troute\n\t\t{\n"
    start = text.index(marker, pos)+len(marker)
    end = text.index("\n\t\t}",start)
    content = "\n".join(f"\t\t\t{a.replace('_','.',1)},{b.replace('_','.',1)};" for a,b in pairs)
    revised = text[:start]+content+text[end:]
    with Path("/out", label+".pnl").open("x") as dst:
        dst.write(revised)
    with Path("/out", label+".adc").open("x") as dst:
        dst.write(adc)


def candidates(text, graph, incoming, name, code, banned):
    packets = dict(nets(text))
    used = {dst for net in packets.values() for _,dst in net}
    for net, pairs in packets.items():
        # Single-sink original paths avoid modifying another sink's access.
        if not net.startswith(("count", "phase", "sender")) or not pairs or len(pairs) > 12:
            continue
        if not re.fullmatch(r"x\d+y\d+_slice\[\d\]\.(?:q|fx?)\[\d\]", pairs[0][0]):
            continue
        if not re.fullmatch(r"x\d+y\d+_slice\[\d\]\.(?:[abcde]|mi)\[\d\]", pairs[-1][1]):
            continue
        branches = [i for i,(_,b) in enumerate(pairs) if "slice[" in b or "pad[" in b]
        if len(branches) > 2:
            continue
        if any(re.fullmatch(r"[abcde]\d",split(b)[2]) for a,b in pairs[:-2]
               if not any(p == b and "slice[" in q for p,q in pairs)):
            continue
        src = pairs[0][1]
        dst = pairs[-1][0]
        if dst not in incoming:
            continue
        x,y,_ = split(src)
        if y > 8 and ("n6end" in code or name.startswith("s6")):
            continue
        if x > 8 and ("e6end" in code or name.startswith("w6")):
            continue
        goal = split(dst)
        retained = []
        if len(branches) == 2:
            # Rebuild both branches on disjoint direct paths, keeping every terminal.
            found = None
            for ix in (-1,0):
                goal1,goal2 = (pairs[branches[ix]], pairs[branches[0 if ix==-1 else -1]])
                if re.fullmatch(r"[abcde]\d",name) and split(goal1[0])[2] != name:
                    continue
                entry = path(graph,src,{goal2[0]},used | {goal1[0]},4)
                if entry:
                    found = goal1, entry+[goal2]
                    break
            if not found:
                continue
            endpoint,retained = found
            dst = endpoint[0]
            goal = split(dst)
        else:
            endpoint = pairs[-1]
        blocked = (used - {b for _,b in pairs[1:-1]}) | {b for _,b in retained}
        if re.fullmatch(r"[abcde]\d",name):
            choices = [dst] if name == goal[2] else []
        elif re.fullmatch(r"[qf]\d",code):
            choices = [f"x{x}y{y}_{name}"] if split(src)[2] == code else []
        elif name.startswith("w2"):
            choices = [f"x3y{r}_{name}" for r in range(max(1,y-2), y+3)]
        else:
            row = 2 if name.startswith("n2") else 3
            choices = [f"x{c}y{row}_{name}" for c in range(max(1,x-2), x+3)]
        for pivot in choices:
            if pivot in banned or pivot in blocked:
                continue
            a,b,_ = split(pivot)
            sources = [w for w in incoming[pivot] if target(w,code,pivot)]
            if len(sources) != 1:
                continue
            root, = sources
            if root in blocked and root != src:
                continue
            if root == src:
                prefix = []
            else:
                prefix = path(graph, src, {root}, blocked | {dst,pivot}, 5)
                if not prefix:
                    continue
            middle = [(f"x{a}y{b}_{code}",pivot)]
            if pivot == dst:
                suffix = []
            else:
                if "6beg" in name:
                    axis = {"s":"n", "w":"e"}[name[0]]
                    xx,yy = (x,5-y) if axis == "n" else (5-x,y)
                    if axis == "n" and y not in (2,3) or axis == "e" and x not in (2,3):
                        continue
                    points = [w for w in graph[pivot] if split(w)[:2] == (xx,yy) and "2beg" in w]
                else:
                    points = [pivot]
                assigned = blocked | {b for _,b in prefix+middle}
                suffix = None
                for point in points:
                    if point in assigned and point != pivot:
                        continue
                    more = path(graph,point,{dst},assigned,6)
                    if more:
                        start = [(f"x{xx}y{yy}_{axis}6end{name[-1]}",point)] if point != pivot else []
                        suffix = start+more
                        break
                if not suffix:
                    continue
            trial = [pairs[0], *retained, *prefix, *middle, *suffix, endpoint]
            check(trial[-2][1] == dst and len({b for _,b in trial}) == len(trial), "path continuity")
            check(not {b for _,b in trial[1:-1]} & (used - {b for _,b in pairs}), "wire conflict")
            if trial != pairs and not any("feedthroughs" in segment for segment in
                    text.split("\n\tnet ")[1:] if segment.startswith(net+"\n")):
                yield net, pivot, trial


def prepare():
    samples = json.loads(Path("/samples.json").read_bytes())
    graph, incoming = fabric()
    layouts = json.loads(Path("/cases.json").read_text())
    wanted = {}
    selected = {}
    for name,driver,known in samples["samples"]:
        former = {place for _,place,_ in known}
        desired = max(0,3-len(former))
        if not desired:
            continue
        banned = set(samples["excluded"][name]) | former
        chosen = []
        wanted[name+"-"+driver] = chosen
        for case in layouts:
            text = Path("/history",case).read_text()
            if name in {"a2", "e4"} and not re.search(rf"\.{name},x\d+y\d+\.slice", text):
                continue
            if name.startswith(("s","n","w")) and "monitor" in case:
                continue
            if re.fullmatch(r"[qf]\d",driver) and not re.search(rf",x\d+y\d+\.{driver};", text):
                continue
            attempt = next(candidates(text, graph, incoming, name, driver, banned), None)
            if not attempt:
                continue
            net, position, trial = attempt
            label = f"p{len(selected):02}"
            selected[label] = (case, net, position, name, driver)
            adc = Path("/pins",case).read_text()
            check(adc.strip() and "LOCATION=P34" in adc and "LOCATION=P50" in adc, "board constraints")
            emit(text, adc, net, trial, label)
            emit(text, adc, net, dict(nets(text))[net], "restore"+label)
            chosen.append(label)
            banned.add(position)
            if len(chosen) == desired:
                break
    with Path("/out/index.json").open("x") as fp:
        json.dump(selected, fp)
    print(json.dumps(dict(cases=list(wanted.values()),count=len(selected))))


if __name__ == "__main__":
    prepare()
