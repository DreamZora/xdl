"""Read frozen predictions against images never mounted for fitting."""
from collections import Counter
import json
from pathlib import Path
import tomllib

from frames import check
from readback import reject


def verify(source, target, selected, sites, model, data, options, locate, report):
    from fit import PIN, at, store
    graph = tomllib.loads(Path("/joint.toml").read_text())
    reserved = {w["bit"] for row in graph["sites"]+graph["switches"] for w in row.get("writes", [])}
    reserved.update(graph["modes"]["ten"]["nodes"][0]["offsets"])
    check(len(reserved) == 2927, "prior divider scope")
    shift, = model["shifts"]
    base = locate("x40y13z0")[0] + shift
    prior = options[PIN[0]][PIN[1]]
    check(sum(v == prior for v in options[PIN[0]].values()) == 1, "ambiguous selector")
    positions = {base+p:v for p,v in prior.items()}
    extra, = set(model["positive"]) - positions.keys()
    check(set(model["positive"]) > {p for p,v in positions.items() if v} and
          not model["negative"], "changed positive positions")
    related = sorted(set(model["positive"]) | positions.keys())
    check(reserved.isdisjoint(related), "overlap with original divider")
    accepted = Counter()
    for key, rows in data.items():
        if key[:2] == PIN:
            continue
        for i, fields in rows:
            bits = selected[i][1]
            accepted["comparisons"] += 1
            for offset, expected in fields.items():
                accepted["verified"] += 1
                if at(bits, offset+shift) != expected:
                    accepted["mismatch"] += 1
                    report.setdefault("first", dict(index=i, role="other_boundary"))
    report["alignment"] = accepted

    def audit(image, settings):
        check(all(at(image, p)==v for p,v in settings.items()), "field mismatch")

    checked = report["target"] = Counter()
    control = None
    for uses, bits in selected:
        measured = [at(bits,p) for p in related]
        if uses:
            checked["selected"] += 1
            checked["wrong"] += sum(at(bits,p)!=v for p,v in positions.items())
            checked["extra_missing"] += int(not at(bits,extra))
            if control is None:
                control = bits
        else:
            checked["absent"] += 1
            checked["false_positive"] += sum(at(bits,p) for p in model["positive"])
            checked["absent_ones"] += sum(measured)
    check(not accepted["mismatch"] and not checked["wrong"] and not checked["absent_ones"] and not checked["false_positive"]
          and not checked["extra_missing"] and control and checked["absent"], "boundary mismatch")
    original = positions | {extra:1}
    audit(control, original)
    errors = [reject("field mismatch", audit, control, original | {p:1-v})
              for p,v in original.items()]
    errors.append(reject("field mismatch", audit, control, {p+1:v for p,v in original.items()}))
    audit(control, original)
    report.update(rejected=errors, restored=True)
    support = report["logic"] = Counter()
    for index, (used, xy) in enumerate(sites):
        bits = selected[index][1]
        for loc in xy:
            x,y = loc
            anchor = locate(f"x{x}y{y}z0")[0]
            support["uses"] += 1
            support["prior_mismatch"] += sum(at(bits,anchor+p)!=v for p,v in prior.items())
            support["extra_mismatch"] += int(not at(bits,anchor+extra-base))
        for x in range(1,40):
            if x%8==0:
                continue
            for y in range(1,71):
                if (x,y) in used:
                    continue
                anchor = locate(f"x{x}y{y}z0")[0]
                support["idle"] += 1
                support["idle_ones"] += at(bits,anchor+extra-base)
    check(support["uses"] and not support["prior_mismatch"], "logic comparison")
    report["independent"] = not support["extra_mismatch"] and not support["idle_ones"]
    check(report["independent"], "additional position not reproduced")
    fields = original
    store("selection.json", dict(source=source.replace(".", "_"), target=target.replace(".", "_"),
                                 fields=sorted(fields.items())))
    report["known_bits"] = len(fields)
