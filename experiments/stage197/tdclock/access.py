"""Separate pin polarities from codes that vary with the access conductor."""
from collections import Counter, defaultdict
from pathlib import Path
import json
import re

from frames import check, parse
from inferred import slices
from reader import ROLES, START, predictor, reference, reject, state

INPUTS = {"CEMUX": "ce", "SRMUX": "sr"}


def verify(fields, codes, local):
    claimed = set(local)
    for z, row in fields.items():
        for pos, _ in row:
            check(pos not in claimed, "overlap")
            claimed.add(pos)
    for z, entry in codes.items():
        for key, info in entry.items():
            polarity = fields[z][list(ROLES).index(key)][0]
            check(polarity in info["positions"], "missing polarity")
            for pos in info["positions"]:
                if pos != polarity:
                    check(pos not in claimed, "overlap")
                    claimed.add(pos)
    return len(claimed)


def access(pnl):
    incoming = defaultdict(list)
    for a, b in re.findall(r"^\s+(x\d+y\d+\.[^,\s]+),(x\d+y\d+\.[^;\s]+);$", pnl, re.M):
        incoming[b].append(a)
    return incoming


def source(incoming, site, key):
    tile, z = site.split("z")
    pin = INPUTS[key]
    name = f"{tile}.slice[{z}].{pin}"
    check(len(incoming[name]) == 1, "pin driver")
    n, = incoming[name]
    result = []
    for _ in range(3):
        label = n.split(".", 1)[1]
        result.append(label)
        if not label.startswith(pin) or len(incoming[n]) != 1:
            break
        n, = incoming[n]
    return "/".join(result)


def main():
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    fields = json.loads(Path("/controls.json").read_text())
    table = json.loads(Path("/codes.json").read_text())
    local = set(locate(START+"z0") + locate(START+"z1"))
    for row in json.loads(Path("/tables-10.json").read_text()).values():
        local.update(row)
    check(len(local) == 192, "table coverage")
    combined = verify(fields, table, local)
    other = dict(fields)
    other["0"] = fields["1"]
    failures = [reject("overlap", verify, other, table, local)]
    incomplete = json.loads(Path("/codes.json").read_text())
    incomplete["1"]["CEMUX"]["positions"] = []
    failures.append(reject("missing polarity", verify, fields, incomplete, local))
    rows = []
    codes = defaultdict(Counter)
    summary = Counter()
    for name in json.loads(Path("/cases.json").read_text()):
        image = parse((Path("/history")/name).read_bytes(), name.split("/")[0])
        path = Path("/boards")/name/"td"
        check(parse((path/"design.bit").read_bytes(), name.split("/")[0]) == image, "history")
        pnl = (path/"design.pnl").read_text()
        incoming = access(pnl)
        for site, params in slices(pnl).items():
            shift = locate(site[:-1]+"0")[0]-locate(START+"z0")[0]
            for key, entry in table[site[-1]].items():
                value = params.get(key)
                if value not in entry["codes"]:
                    summary["undeclared"] += 1
                    continue
                path_id = "constant"
                if value not in ("1","0"):
                    path_id = source(incoming, site, key)
                    if len(failures) == 2:
                        failures.append(reject("pin driver", source, defaultdict(list), site, key))
                        check(source(incoming, site, key) == path_id,"restored")
                observed = [state(image,p+shift) for p in entry["positions"]]
                mask = "".join(str(a ^ b) for a,b in zip(observed,entry["codes"][value], strict=True))
                wrong = any(bit == "1" for bit in mask)
                summary["wrong" if wrong else "matched"] += 1
                if wrong:
                    summary[key+"="+value] += 1
                identity = (site[-1], key, value, path_id)
                codes[identity][mask] += 1
                rows.append((site, key, value, path_id, mask, name))
    check(summary["wrong"] == 54 and summary["matched"] == 636, "original failure count")
    with Path("/prepared/access.json").open("x") as f:
        json.dump(rows,f,indent=2)
    conflicts = [v for v in codes.values() if len(v)>1]
    print(json.dumps(dict(summary=summary, distinct_local_fields=combined, rejected=failures,
                          paths=len(codes), conflicting_paths=len(conflicts),
                          conflicting_samples=sum(sum(v.values()) for v in conflicts)), indent=2))


if __name__ == "__main__":
    main()
