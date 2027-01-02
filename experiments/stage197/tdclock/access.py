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
    tx,ty = map(int, re.fullmatch(r"x(\d+)y(\d+)", tile).groups())
    x,y = map(int, re.fullmatch(r"x(\d+)y(\d+)", n.split(".")[0]).groups())
    return "/".join(result), tx-x, ty-y


def expected_mask(site, key, source_id, size, *, extended, common=False):
    label, dx, dy = source_id
    local = label.split("/")[-1]
    mask = [0]*size
    if common:
        memory = site[-1] in "01"
        track = "3" if memory else "4"
        if (local,dx,dy) in (("n2end"+track,0,0),("e2mid"+track,0,0),("n2mid"+track,0,1)):
            mask[int(key=="SRMUX" or site[-1]=="1")] = 1
        elif memory and key=="CEMUX" and local in ("local2","local4") and not (dx or dy):
            mask[1+int(site[-1])] = 1
        return mask
    if site[-1] in "01":
        if (local, dx, dy) in (("e2mid3",0,0), ("n2mid3",0,1)):
            mask[int(key=="SRMUX" or site[-1]=="1")] = 1
        elif key=="CEMUX" and local in ("local2","local4") and not (dx or dy):
            mask[1+int(site[-1])] = 1
        elif extended and key=="SRMUX" and (local,dx,dy)==("n2end3",0,0):
            mask[1] = 1
    elif extended and key=="CEMUX" and (local,dx,dy)==("e2mid4",0,0):
        mask[0] = 1
    return mask


def test_controls(locate, table, names):
    def require_code(image, addresses, expected):
        check([state(image, pos) for pos in addresses] == expected, "control code")
    known = set()
    summary = {"seen": Counter(), "reserve": Counter()}
    extended = len(names)>36
    common = len(names)>54
    if extended:
        summary["fresh"] = Counter()
    if common:
        import native
        summary["serial"] = Counter()
        envelope = native.template(Path("/history", names[0]).read_bytes())
    details = []
    for name in names:
        group = "seen" if name in names[:12] else "reserve" if name in names[:36] else "fresh"
        if name in names[54:]:
            group = "serial"
        counts = summary[group]
        path = Path("/boards")/name/"td"
        pnl = (path/"design.pnl").read_text()
        incoming = access(pnl)
        pred = []
        for site, params in slices(pnl).items():
            shift = locate(site[:-1]+"0")[0]-locate(START+"z0")[0]
            for key, entry in table[site[-1]].items():
                value = params.get(key)
                if value not in entry["codes"]:
                    counts["undeclared"] += 1
                    continue
                conductor = ("constant",0,0) if value in ("0","1") else source(incoming, site, key)
                identity = ("M" if site[-1] in "01" else "L", key, conductor)
                if group == "seen" or (extended and group=="reserve") or (common and group=="fresh"):
                    known.add(identity)
                original = entry["codes"][value]
                change = expected_mask(site, key, conductor, len(original),extended=extended,common=common)
                address = [p+shift for p in entry["positions"]]
                pred.append((identity, address, original, change, site))
        raw = (path/"design.bit").read_bytes()
        image = parse(raw, name.split("/")[0])
        if group in ("seen","reserve"):
            check(image==parse((Path("/history")/name).read_bytes(), name.split("/")[0]), "history")
        query = []
        counts["designs"] += 1
        for identity, address, original, change, site in pred:
            observed = [state(image, p) for p in address]
            final = [a ^ b for a,b in zip(original,change,strict=True)]
            if group == "serial":
                query.extend(zip(address,final,strict=True))
            if identity not in known:
                counts["new_access"] += 1
            if extended:
                old = expected_mask(site,identity[1],identity[2],len(original),extended=common)
                if old != change:
                    counts["added_"+identity[0]] += 1
                    if observed != [a ^ b for a,b in zip(original,old,strict=True)]:
                        counts["old_rejected"] += 1
                if observed == final and "wrong_bit_rejected" not in counts:
                    copy = image.copy()
                    frame, pos = divmod(address[0], 3904)
                    damaged = bytearray(copy[frame])
                    damaged[pos//8] ^= 1 << (7 - pos%8)
                    copy[frame] = bytes(damaged)
                    reject("control code", require_code, copy, address, final)
                    require_code(image, address, final)
                    counts["wrong_bit_rejected"] += 1
            counts["tested"] += 1
            if observed != original:
                counts["baseline_wrong"] += 1
            if observed != final:
                counts["wrong"] += 1
                counts["wrong_new" if identity not in known else "wrong_known"] += 1
                details.append((name, identity, site, observed, original, final))
            elif observed != original:
                counts["corrected"] += 1
            if expected_mask(site,identity[1],(identity[2][0],0,0),len(original),extended=extended,common=common) != change:
                counts["sensitive_to_location"] += 1
        if group == "serial":
            output = Path("/prepared") / str(names.index(name))
            with output.with_suffix(".json").open("x") as f:
                json.dump(query,f)
            with output.with_suffix(".toml").open("x") as f:
                f.write(Path("/part").read_text() + "\n" + native.envelope(raw,envelope,"yadan_monitor"))
    check(summary["seen"]["baseline_wrong"]==54 and summary["seen"]["tested"]==690,"training scope")
    check(summary["reserve"]["designs"]==24 and summary["reserve"]["tested"]>0,"reserved layouts")
    if extended and not common:
        check(summary["fresh"]["designs"]==18 and summary["fresh"]["tested"]>0,"new layouts")
        check(summary["reserve"]["added_M"]==21 and summary["reserve"]["added_L"]==4,"new codes")
    if common:
        check(summary["serial"]["designs"]==24 and summary["fresh"]["designs"]==18, "new designs")
    with Path("/prepared/unresolved.json").open("x") as f:
        json.dump(details, f)
    return summary


def main():
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    fields = json.loads(Path("/controls.json").read_text())
    table = json.loads(Path("/codes.json").read_text())
    local = set(locate(START+"z0") + locate(START+"z1"))
    for row in json.loads(Path("/tables-10.json").read_text()).values():
        local.update(row)
    check(len(local) == 192, "table coverage")
    combined = verify(fields, table, local)
    names = json.loads(Path("/cases.json").read_text())
    if len(names) > 12:
        controls = test_controls(locate, table, names)
        print(json.dumps(controls,indent=2))
        fresh = controls.get("serial", controls.get("fresh"))
        untested = fresh is not None and (not fresh["added_M"] or not fresh["added_L"])
        return int(untested or any(row["wrong"] for row in controls.values()))
    other = dict(fields)
    other["0"] = fields["1"]
    failures = [reject("overlap", verify, other, table, local)]
    incomplete = json.loads(Path("/codes.json").read_text())
    incomplete["1"]["CEMUX"]["positions"] = []
    failures.append(reject("missing polarity", verify, fields, incomplete, local))
    rows = []
    codes = defaultdict(Counter)
    summary = Counter()
    for name in names:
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
                path_id = ("constant",0,0)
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
                identity = (site[-1], key, value, path_id[0])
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
    raise SystemExit(main())
