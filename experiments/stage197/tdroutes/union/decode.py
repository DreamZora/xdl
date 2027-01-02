"""Resolve codes against real physical predecessors, including every equal-valued spelling."""
from copy import deepcopy

from fanout import flip
from frames import check
from pins import at
from projection import frames
from readback import reject
from routes import read_pass
from tiles import split, tile
from witness import resolves


def explain(dst, src, rows, profiles, locate, incoming, proofs, boundary):
    """Classify the observed bits without assuming any particular option was selected."""
    if incoming[dst].count(src) != 1:
        return "adjacency"
    x, y, name = split(dst)
    base = locate(f"x{x}y{y}z0")[0]
    code = {p-base:v for p,v in rows.items()}
    corpus = profiles.get(name, {})
    matches = [k for k,v in corpus.items() if v == code]
    if not tile(x,y):
        ref = boundary.get(dst)
        if not ref or y != 0 or ref["src"] != src:
            return "outside"
        if set(ref["positions"]) != rows.keys() or len(rows) != len(ref["positions"]):
            return "boundary extent"
        actual = [rows[p] for p in ref["positions"]]
        if ref["codes"].count(actual) != 1:
            return "boundary selection"
        return "confirmed"
    if not matches:
        return "unknown_source"
    if len(matches) == 1:
        return "confirmed"
    if resolves(proofs.get(dst), dst, src, corpus, code, incoming[dst]):
        return "confirmed"
    return "ambiguous_code"


def decode(plan, image, evidence):
    """Walk from the sink to the driving electrode before comparing with the proposed route."""
    links, values = {}, {}
    for dst, trail in plan["paths"].items():
        visited = []
        node = dst
        while node not in plan["signals"]:
            check(node not in visited and node in plan["choices"], "cycle or incomplete route")
            visited.append(node)
            if node in plan["passes"]:
                fields = read_pass(image, *plan["passes"][node])
            else:
                addresses = next(iter(plan["choices"][node].values()))
                fields = {p:at(image,p) for p in addresses}
            drivers = [s for s,code in plan["choices"][node].items() if code == fields]
            check(len(drivers) == 1, "unrecognized or duplicate selector")
            source, = drivers
            if node not in plan["passes"]:
                check(explain(node, source, fields, *evidence) == "confirmed", "insufficient evidence")
            if node not in links:
                check(values.keys().isdisjoint(fields), "overlapping destinations")
                values.update(fields)
                links[node] = source
            check(links[node] == source, "branch conflict")
            node = source
        check(node == plan["target"][dst][2], "wrong electrode")
        check(visited == trail, "changed path")
    check(plan["active"].keys() == links.keys(), "unused assignment")
    return links, values


def faults(plan, added, raw, evidence):
    image = frames(raw)
    initial = decode(plan, image, evidence)
    profiles, locate, incoming, proofs, boundary = evidence
    reversed_in = {wire:list(reversed(arcs)) for wire,arcs in incoming.items()}
    check(decode(plan,image,(profiles,locate,reversed_in,proofs,boundary)) == initial, "arc order")
    results = []
    dst = min(added)
    source, field = plan["active"][dst]
    extra = deepcopy(plan)
    extra["choices"][dst]["not_an_equivalent_source"] = field.copy()
    results.append(reject("unrecognized or duplicate selector", decode, extra, image, evidence))
    repeated = dict(incoming)
    repeated[dst] = incoming[dst] + [source]
    results.append(reject("insufficient evidence", decode, plan, image,
                          (profiles, locate, repeated, proofs, boundary)))
    controls = 0
    for target in sorted(added):
        _, code = plan["active"][target]
        if target in plan["passes"]:
            reason = "pass truth"
        else:
            reason = "unrecognized or duplicate selector"
        p = next(p for p in code if (code | {p:1-code[p]}) not in plan["choices"][target].values())
        reject(reason, decode, plan, flip(raw,p), evidence)
        controls += 1
    alias_controls = 0
    for target in sorted(proofs.keys() & plan["active"].keys()):
        incomplete = proofs.copy()
        del incomplete[target]
        results.append(reject("insufficient evidence", decode, plan, image,
                              (profiles, locate, incoming, incomplete, boundary)))
        alias_controls += 1
    check(initial == decode(plan,frames(raw),evidence), "readback recovery")
    return dict(reversed=True, faulty_fields=controls, removed_proofs=alias_controls, rejected=results)
