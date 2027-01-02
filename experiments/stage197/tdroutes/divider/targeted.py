"""Install the separately observed selector bank; no change to frozen readers."""
import json
from pathlib import Path

from frames import check


def install(profiles, locate):
    rows = json.loads(Path("/targeted.json").read_bytes())
    existing = {offset for codes in profiles.values() for offset in next(iter(codes.values()))}
    bases = [locate(f"x{x}y{y}z0")[0] for x in range(1,40) for y in range(1,71) if x % 8]
    assigned = {b+p for p in existing for b in bases}
    for name, item in rows.items():
        keys = item["offsets"]
        check(len(keys) == len(set(keys)) > 0, "repeated target offset")
        if name in profiles:
            codes = profiles[name]
            check(all(set(keys) == set(row) for row in codes.values()), "changed original width")
        else:
            codes = profiles[name] = {}
            for p in keys:
                locations = {b+p for b in bases}
                check(assigned.isdisjoint(locations) and 0 <= min(locations) and
                      max(locations) < 1259*3904, "targeted overlap")
                assigned.update(locations)
        for source, bits in item["codes"]:
            check(set(bits) <= {0,1} and tuple(source) not in codes, "repeated source")
            codes[tuple(source)] = dict(zip(keys, bits, strict=True))
    return sum(len(item["codes"]) for item in rows.values())


def expand(table, text, profiles, locate, previous):
    import paths
    check(len(previous["paths"]) == 73 and len(previous["active"]) == 185, "before targeted")
    added = install(profiles, locate)
    plan, result = paths.analyze(table, text, profiles, locate, True)
    former = previous["paths"]
    current = plan["paths"]
    retained = current.keys() & former.keys()
    check(all(former[p] == current[p] for p in retained), "changed former route")
    check(all(previous["active"][k] == plan["active"][k] for k in
              previous["active"].keys() & plan["active"].keys()), "changed active fields")
    result["targeted"] = dict(sources=added, retained=len(retained), added=len(current)-len(retained),
                              withdrawn=len(former)-len(retained))
    return plan, result
