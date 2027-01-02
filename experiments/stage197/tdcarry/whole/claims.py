"""Cross-check new claims from separate packages with the original seven edits."""
import json
from pathlib import Path
import sys

from frames import check, parse
from trees import connect, endpoints, track
from inventory import count_writes, declarations
from readback import reject
from prior import CASES, REVISION, bitmap, summary
from scope import active, additions, audit_expansion, claim, faults, footprint, load


def declared(name, graph, previous):
    """Only independently nominated producers may claim the new addresses."""
    if name == "output":
        controls = json.loads(Path("/codes.json").read_bytes())
        groups = claim((k,{int(p):v for p,v in points.items()}) for k,points in controls.items())
        check({k:len(v) for k,v in groups.items()} == dict(d=10, ce=12, rst=4, clk=7, entry=9),
              "control fields")
        return {p:v for group in groups.values() for p,v in group.items()}
    if name == "modes":
        extra = json.loads(Path("/extra.json").read_bytes())
        groups = claim((site,dict(rows)) for site,rows in extra.items())
        check(all(len(groups[k]) == len(v) for k,v in extra.items()), "mode aliases")
        return {p:v for group in groups.values() for p,v in group.items()}
    settings = {}
    edges = graph["switches"]
    if name == "ties":
        owners = [s for s in graph["sites"] if s["name"] in {f"segment{i}" for i in range(6)}]
        owners += [s for s in edges if s["name"] == "tie_release"]
        check(len(owners) == 7, "ties")
    else:
        prefix = dict(reset="reset", helper="hop_aux", routes="hop_union_")[name]
        owners = [s for s in edges if s["name"].startswith(prefix)]
    for s in owners:
        for w in s["writes"]:
            if name == "ties" and "mode" in s and w["bit"] in previous:
                continue
            check(settings.setdefault(w["bit"],w["value"]) == w["value"], "owner collision")
    return settings


def same_owner(expected, rows):
    actual = {}
    for p, site, value in rows:
        check(p not in actual, "written twice")
        actual[p] = site, value
    check(actual == expected, "wrong owner or level")


def reconcile(groups, packages, combined):
    """A wire experiment also varied its E7 controls. Verify their *other* owner."""
    check(json.loads(Path("/verified.json").read_bytes())["valid"] is True, "control verification")
    rejected = [reject("same-value claims", claim, groups.items())]
    extra = json.loads(Path("/extra.json").read_bytes())
    owners = {p:(site,v) for site,rows in extra.items() for p,v in rows}
    check(len(extra) == 13 and len(owners) == 75, "modes")
    common = groups["modes"].keys() & groups["ties"].keys()
    nominated = {}
    for i in (1,3,5):
        site = f"segment{i}"
        highs = {p:(site,v) for p,v in extra[site] if v}
        check(len(highs) == 6 and len(extra[site]) == 10, "mode word")
        nominated.update(highs)
    check(common == nominated.keys(), "unexpected tie/selection overlap")
    for name in ["ties", "modes"] + (["combined"] if "modes" in combined else []):
        expected = nominated if name == "ties" else owners
        part = packages[name]
        present = [(w["bit"],s["name"],w["value"]) for s in part["sites"] + part["switches"]
                   for w in s.get("writes",[]) if w["bit"] in owners]
        same_owner(expected, present)
    (p,s,v), *rest = present
    for label, rows in [("written twice", present + [(p,s,v)]),
                        ("wrong owner or level", [(p,s+"x",v), *rest]),
                        ("wrong owner or level", [(p,s,1-v), *rest]),
                        ("wrong owner or level", rest)]:
        rejected.append(reject(label, same_owner, expected, rows))
    same_owner(expected, present)
    revised = groups | {"ties":{p:v for p,v in groups["ties"].items() if p not in common}}
    return claim(revised.items()), dict(assigned_to_modes=len(common), rejected=rejected)


def audit():
    revision, merged, *labels = sys.argv[1:]
    check(REVISION == revision, "producer version")
    packages = {k:load(f"/{k}/device.toml") for k in labels}
    original = packages["original"]
    previous = footprint(original)
    check(len(previous) == 2927, "prior window")
    report = dict(revision=revision, python=sys.version.split()[0], baseline=len(previous),
                  cases={}, board="not_run", timing="not_verified", full_bitstream="incomplete")
    for name, graph in packages.items():
        root = Path("/"+name)
        if name == "combined":
            producer = json.loads((root/"producer.json").read_bytes())["revision"]
            if producer != REVISION:
                check(producer == "b8f04b7f200c143107c438f57d84cf327f44d7a753a3f26c6f08b3200cfb8757"
                      and (root/"revision.txt").read_text().strip() == producer, "combined producer")
            report["combined_revision"] = producer
        else:
            check((root/"revision.txt").read_text().strip() == REVISION, "producer")
        check(graph["recipe"] == original["recipe"], "recipe")
    raw = {k:declared(k,g,previous) for k,g in packages.items() if k not in ("original","combined")}
    if Path("/verified.json").exists():
        claims, report["shared"] = reconcile(raw, packages, merged.split(","))
    else:
        claims = claim(raw.items())
    for name in ("taps", "enables", "l_enable"):
        if name in merged.split(","):
            claims[name] = site_additions(name, packages["combined"])
    for name in ("leaves","fx","ingress","arcs","pad_reset"):
        if name in merged.split(","):
            claims[name] = switches(name, packages["combined"])
    if "unused" in merged.split(","):
        claims["unused"], report["unused_checks"] = pads(packages["combined"])
    if "boundary" in merged.split(","):
        claims["boundary"], report["boundary_checks"] = boundary(packages["combined"])
    claim(claims.items())
    if "arcs" in merged.split(","):
        report["retained"] = declarations(packages)
    report["groups"] = {k:dict(bits=len(g),ones=sum(g.values())) for k,g in claims.items()}
    selected = {k:{k:g} for k,g in raw.items()}
    selected["output"]["reset"] = raw["reset"]
    if merged:
        selected["combined"] = claim((k,claims[k]) for k in merged.split(","))
    for name, groups in selected.items():
        check(footprint(packages[name]) == previous.union(*groups.values()), "declared scope")
    first = {}
    for case, (key, _, _, count) in CASES.items():
        ref = parse(Path(f"/{case}.bit").read_bytes(), "yadan_blink")
        if case == "base":
            check(parse(Path("/output.bit").read_bytes(), "yadan_blink") == ref, "different pad reference")
            initial = int.from_bytes(b"".join(ref),"big")
        truth = int.from_bytes(b"".join(ref),"big")
        check((truth ^ initial).bit_count() == count, "different target edit")
        before, old = active(original, Path("/original",case), key)
        remaining = truth & ~bitmap(previous)
        check(remaining.bit_count() == 398, "different baseline")
        groups_checked = set()
        outputs = report["cases"][case] = {}
        for name, groups in selected.items():
            if name == "output" and case != "base":
                continue  # The separate pad experiment used a different edit sequence.
            graph = packages[name]
            after, chosen = active(graph, Path("/"+name,case), key)
            added = additions(old, chosen, previous, footprint(graph))
            result = audit_expansion(before, after, ref, previous, groups, committed=added)
            if name == "combined" and "ingress" in groups:
                if "pad_reset" in groups:
                    report.setdefault("pad_reset", {})[case] = pad_reset(graph, Path("/combined",case), groups["pad_reset"])
                if "arcs" in groups:
                    report.setdefault("arc_activation", {})[case] = arcs(graph, case)
                if "boundary" in groups:
                    report.setdefault("clock_entry", {})[case] = verify_entry(graph, Path("/combined",case))
                report.setdefault("ingress", {})[case] = ingress(Path("/combined", case), case, groups["ingress"])
                report.setdefault("inventory", {})[case] = count_writes(
                    graph, Path("/combined", case), case, chosen, after, ref, groups.get("l_enable", {}))
            groups_checked.update(groups)
            outputs[name] = dict(covered=result["covered"], remaining_ones=result["remaining_ones"],
                                 new_writes=len(added))
            if case == "base":
                first[name] = after
                if name == "reset":
                    report["rejected"] = faults(before, after, ref, previous, groups, added)
            check((int.from_bytes(b"".join(first[name]),"big") ^ int.from_bytes(b"".join(after),"big"))
                  == truth ^ initial, "unexpected edit")
            if case == "restore":
                check(after == first[name], "missing restoration")
        # This projects *counts*, never an image. There may not be one producer
        # that has delivered this union or even a solution using all these edges.
        computed = {p:v for k in groups_checked for p,v in claims[k].items()}
        outputs["separate_union"] = dict(groups=sorted(groups_checked),
            covered=len(previous)+len(computed), additional_ones=sum(computed.values()),
            remaining=summary(remaining & ~bitmap(computed)))
    report["restored"] = True
    print(json.dumps(report, indent=2))


def site_additions(label, package):
    """A shared enable is owned by a specific slice, not by a coincident value."""
    rows = json.loads(Path("/"+label+".json").read_bytes())
    effects = {}
    for site, items in rows.items():
        check(len(dict(items)) == len(items), "repeated position in site")
        if label in ("enables","l_enable"):
            owner, sep, _ = site.partition("q")
            check(sep and len(items) in ((2,3) if label == "enables" else (1,)), "enable control width")
        else:
            owner = site
            check(owner in ("segment1", "segment3", "segment5") and len(items) == 1, "tap owner")
        check(effects.setdefault(owner, dict(items)) == dict(items), "different settings in slice")
    claim(effects.items())
    values = {p:v for group in effects.values() for p,v in group.items()}
    if label == "enables":
        check((len(rows),len(effects),len(values)) == (49,14,38), "enable inventory")
    elif label == "l_enable":
        old = json.loads(Path("/enables.json").read_bytes())
        check({k for k,v in old.items() if len(v) == 2} == rows.keys(), "previous L controls")
        check((len(rows),len(effects),len(values),sum(values.values())) == (16,4,4,4), "L controls")
        for section in effects:
            check(section[-1] in "23" and all(f"{section}q{i}_{mode}" in rows
                  for i in (0,1) for mode in ("clear","load")), "slice variants")
    else:
        check(len(values) == 3, "tap inventory")
    actual = {}
    for item in package["sites"] + package["switches"]:
        selected = [(w["bit"],w["value"]) for w in item.get("writes",[]) if w["bit"] in values]
        if selected:
            check("mode" in item and len(dict(selected)) == len(selected), "unexpected owner")
            check(item["name"] not in actual, "duplicate site")
            actual[item["name"]] = dict(selected)
    check({k:dict(row) for k,row in rows.items()} == actual, "missing or changed site control")
    return values


def switches(label, package):
    rows = json.loads(Path("/"+label+".json").read_bytes())
    expected = {name:dict(entries) for name,entries in rows.items()}
    check(all(len(entries) == len(expected[name]) for name,entries in rows.items()), "duplicate switch bit")
    values = {}
    for settings in expected.values():
        for p,v in settings.items():
            check(values.setdefault(p,v) == v, "opposed switch groups")
    if label == "leaves":
        check(len(rows) == 20 and len(values) == 26 and sum(values.values()) == 5, "leaf count")
        clock = {s:v for s,v in expected.items() if not s.startswith("reset")}
        check(len(clock) == 6 and all(len(v) == 4 and clock[s[:-1]+"0"] == clock[s[:-1]+"3"]
                                      for s,v in clock.items()), "rail choices")
    elif label == "pad_reset":
        check(expected.keys() == {"p23_rst_0_0","p23_rst_1_1"} and
              expected["p23_rst_0_0"] == expected["p23_rst_1_1"] and
              len(values) == sum(values.values()) == 1, "reset alternatives")
    elif label == "arcs":
        check(len(expected) == len(values) == sum(values.values()) == 14, "arc count")
    elif label == "ingress":
        check(len(expected) == 12 and len(values) == 6 and sum(values.values()) == 6, "ingress count")
        check(all(len(v) == 1 and expected[s[:-1]+"0"] == expected[s[:-1]+"3"]
                  for s,v in expected.items()), "M rail choices")
    else:
        check(label == "fx", "unexpected supplement")
        check(len(rows) == len(values) == 3, "fx count")
    actual = {}
    for item in package["sites"] + package["switches"]:
        selected = [(w["bit"],w["value"]) for w in item.get("writes",[]) if w["bit"] in values]
        if selected:
            check("from" in item and len(dict(selected)) == len(selected), "not a distinct switch")
            check(item["name"] not in actual, "duplicate switch")
            actual[item["name"]] = dict(selected)
    check(actual == expected, "switched declaration")
    return values


def pads(package):
    fields = json.loads(Path("/unused.json").read_bytes())
    check(fields["pins"] == dict(clk="34", key_n="50", led="23"), "pad experiment")
    led, = [s for s in package["sites"] if s["name"] == "led"]
    anchor = dict(site="led", **led["writes"][0])
    points = fields["none"] + fields["keeper"]
    check(len(fields["none"]) == 63 and len(points) == len(set(points)) == 126, "policy axes")
    expected = [dict(resource="idle_pad_set",bit=p,value=False) for p in points]
    def verify(groups):
        check(len(groups) == 1 and groups[0]["name"] == "unused_pullup", "not a pull-up")
        check(groups[0]["triggers"] == ["led"], "wrong unused-pad trigger")
        check(groups[0]["members"] == [anchor,*expected], "unused-pad members")
    groups = [g for g in package["groups"] if g["name"] == "unused_pullup"]
    verify(groups)
    rejected = [reject("not a pull-up", verify, []),
                reject("wrong unused-pad trigger", verify, [dict(groups[0],triggers=["clk"])]),
                reject("unused-pad members", verify, [dict(groups[0],members=[anchor,*expected[1:]])])]
    verify(groups)
    old = {w["bit"] for s in package["sites"]+package["switches"] for w in s.get("writes",())}
    check(old.isdisjoint(points), "unused control overlaps")
    return dict.fromkeys(points,0), rejected


def ingress(root, case, fields):
    rows, terms, _ = endpoints(Path("/"+case+".pnl").read_text(), True)
    paths = connect(rows, terms)
    expected = {}
    count = 0
    for path in paths.values():
        if not path[-3].endswith(".clk0"):
            continue
        name = path[-3].split(".")[0] + "m"
        rail = track(path)
        check(expected.setdefault(name,rail) == rail, "mixed M rails")
        count += 1
    check(len(expected) == 6 and count == 10, "M tap count")
    bindings = json.loads((root/"report.json").read_bytes())["device_bindings"]
    layout = json.loads((root/"layout.json").read_bytes())
    by_id = {(s["from"],s["index"]):s for s in bindings["switches"]}
    active = [by_id[tuple(h)] for path in layout["routes"].values() for h in path]
    actual = {}
    for switch in active:
        for w in switch["writes"]:
            if w["bit"] in fields:
                check(w["bit"] not in actual, "repeated M ingress")
                actual[w["bit"]] = switch["name"],w["value"]

    def validate(assigned):
        check({k:v for k,(_,v) in assigned.items()} == fields, "wrong ingress request")
        check({name for name,_ in assigned.values()} == {tap+rail for tap,rail in expected.items()},
              "wrong M branch")

    validate(actual)
    result = dict(users=count, taps=len(expected), rail0=sum(v == "0" for v in expected.values()))
    if case == "base":
        key = min(actual)
        name,level = actual[key]
        result["rejected"] = [reject("wrong M branch", validate, actual | {key:(name[:-1]+"0",level)}),
                              reject("wrong ingress request", validate, actual | {key:(name,1-level)}),
                              reject("wrong ingress request", validate, {k:v for k,v in actual.items() if k != key})]
        validate(actual)
    return result


def boundary(graph):
    fields = json.loads(Path("/boundary.json").read_bytes())
    outputs = json.loads(Path("/activation.json").read_bytes())
    expected = {k:dict(v) for k,v in (outputs | fields["sites"] | fields["switches"]).items()}
    expected["persistent_pins"] = dict(fields["config"])
    claim(expected.items())
    check({k:len(v) for k,v in expected.items()} == dict(clk=2, key_n=2, global_in=1, global_mux=3,
          P23=4, led=6, persistent_pins=2), "calibrated positions")
    values = {p:v for entries in expected.values() for p,v in entries.items()}
    sites = {s["name"]:s for s in graph["sites"]}
    actual = {}
    for s in graph["sites"]+graph["switches"]:
        selected = {w["bit"]:w["value"] for w in s.get("writes",[]) if w["bit"] in values}
        if selected:
            actual[s["name"]] = selected
    check(len(graph["groups"]) == 2, "group inventory")
    group = graph["groups"][1]
    anchor, *members = group["members"]
    check(anchor == dict(site="clk",**sites["clk"]["writes"][0]) and group["triggers"] == ["clk"],
          "control trigger")
    check(all(s["resource"] == "persistent_control" for s in members), "control resource")
    actual[group["name"]] = {w["bit"]:w["value"] for w in members}

    def verify(row):
        check(row == expected, "boundary control")

    verify(actual)
    omitted = actual | {"persistent_pins":dict(list(actual["persistent_pins"].items())[1:])}
    rejected = [reject("boundary control", verify, omitted)]
    verify(actual)
    return values, rejected


def verify_entry(graph, root):
    layout = json.loads((root/"layout.json").read_bytes())
    table = json.loads((root/"report.json").read_bytes())["device_bindings"]
    edges = {(s["from"],s["index"]):s["name"] for s in table["switches"]}
    nets = {edges[tuple(hop)]:net for net,path in layout["routes"].items() for hop in path}
    clk, = [graph["sites"][i] for i in layout["sites"] if graph["sites"][i]["name"] == "clk"]

    def trace(origin, used):
        check(origin == "clock_pad_out", "old clock entry")
        chain = [s for s in graph["switches"] if s["from"] in (origin,"clock_global")]
        check({s["name"]:(s["from"],s["to"]) for s in chain} == {
            "global_in":(origin,"clock_global"),"global_mux":("clock_global","source")}, "clock chain")
        check(used["global_in"] == used["global_mux"] == used["spine3"], "different clock net")
        if "spine0" in used:
            check(used["spine0"] == used["spine3"], "split clock net")

    origin = clk["pins"]["p"]
    trace(origin,nets)
    rejected = []
    if root.name == "base":
        rejected = [reject("old clock entry", trace, "source", nets),
                    reject("different clock net", trace, origin, nets | {"global_in":"other"})]
        trace(origin,nets)
    return dict(rails=1+int("spine0" in nets), rejected=rejected)


def arcs(graph, case):
    old = load("/prior-edges.toml")
    record = json.loads(Path("/arcs.json").read_bytes())
    wanted = {name:dict(pairs) for name,pairs in record.items()}

    def selected(root):
        layout = json.loads((root/"layout.json").read_bytes())
        table = json.loads((root/"report.json").read_bytes())["device_bindings"]
        edges = {(s["from"],s["index"]):s["name"] for s in table["switches"]}
        return {edges[tuple(hop)]:net for net,path in layout["routes"].items() for hop in path}

    def identity(values):
        check(values == wanted, "changed switch owner")

    previous = {s["name"]:s for s in old["switches"]}
    before = selected(Path("/old",case))
    after = selected(Path("/combined",case))
    check(wanted.keys() <= before.keys() & after.keys(), "not selected")
    actual = {}
    for s in graph["switches"]:
        name = s["name"]
        if name not in wanted:
            continue
        old_edge = previous[name]
        check(before[name] == after[name] and all(s[k] == old_edge[k] for k in ("from","to")),
              "switch identity")
        prior = {w["bit"]:w["value"] for w in old_edge["writes"]}
        settings = {w["bit"]:w["value"] for w in s["writes"]}
        check(prior.items() <= settings.items(), "old selector settings")
        actual[name] = {p:v for p,v in settings.items() if p not in prior}
    identity(actual)
    result = dict(selected=len(actual), edges=len(after), assigned=sum(map(len,actual.values())))
    if case == "base":
        a,b = sorted(actual)[:2]
        result["rejected"] = reject("changed switch owner", identity, actual | {a:actual[b],b:actual[a]})
        identity(actual)
    return result


def pad_reset(graph, root, fields):
    old = load("/prior-edges.toml")
    labels = ("p23_rst_0_0", "p23_rst_1_1")
    original = {s["name"]:s for s in old["switches"] if s["name"] in labels}
    first, second = (original[k] for k in labels)
    check(first["to"] == second["to"] and first["from"] != second["from"], "pad alternatives")
    check(all(({**s,"writes":[w for w in s["writes"] if w["bit"] not in fields]} == original[s["name"]])
              for s in graph["switches"] if s["name"] in labels), "changed pad predecessor")
    table = json.loads((root/"report.json").read_bytes())["device_bindings"]
    layout = json.loads((root/"layout.json").read_bytes())
    names = {(s["from"],s["index"]):s["name"] for s in table["switches"]}
    routes = [{names[tuple(h)] for h in path} for path in layout["routes"].values()]
    owners = [path & set(labels) for path in routes if path.intersection(labels)]

    def verify(uses):
        check(uses == [{labels[0]}], "wrong active branch")
    result = dict(checked=2, active=len(owners))
    verify(owners)
    if root.name == "base":
        result["rejected"] = [reject("wrong active branch", verify, [{labels[1]}]),
                              reject("wrong active branch", verify, [set(labels)])]
        verify(owners)
    return result


if __name__ == "__main__":
    audit()
