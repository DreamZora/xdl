"""Discriminate full constant-selector patterns from single inversion bits."""
from collections import Counter
import json
from pathlib import Path
import re

from inferred import slices
from reader import state, reference, predictor, differences, payload, check, ROLES, START
from frames import parse


def sample(root, key, which):
    ref = root/key
    check(json.loads((ref/"sample.json").read_bytes())["steps"][0]["exit_code"]==0, "TD status")
    p = ref/"td"
    ports = (p/"route.sdf").read_text()
    attrs = slices((p/"design.pnl").read_text())
    check(len(attrs)==1 and next(iter(attrs))==root.name, "wrong location")
    circuit = [(p/"design.pnl").read_text().split("Pnl Version: 2.0",1)[1]]
    for stage in ("gate","route"):
        circuit.append((p/(stage+".v")).read_text().split("module truth_probe",1)[1])
    for bit, name, fixed in ((1,"CEMUX","1"), (2,"SRMUX","0")):
        want = fixed if which & bit else ROLES[name][0]
        check(attrs[root.name][name] == want, "wrong physical selection")
        pin = name[:-3].lower()
        present = not (which & bit)
        check((f"element/{pin} " in ports) == present and
              (f"SETUPHOLD {pin} " in ports) == present, "control arcs")
        circuit[0] = circuit[0].replace(name+":"+want, name)
        for k in (1,2):
            literal = f'.{name}("{want}")'
            check(literal in circuit[k], "missing mux")
            circuit[k] = circuit[k].replace(literal,name)
    return circuit, payload((p/"design.bit").read_bytes())


def calibrate(locate, fields):
    data = {}
    for z, rows in fields.items():
        site = START+"z"+z
        reference, image = sample(Path("/first",site),"0",0)
        delta = {}
        data[z] = {}
        for n, selector, key in ((1, "CEMUX","1"), (2, "SRMUX","0")):
            target, new = sample(Path("/constant",site),str(n),n)
            check(target == reference, "different circuit")
            diff = differences(new,image)
            check(len(diff)==(3 if n==1 and z in "01" else 2), "changed constant")
            delta[selector] = diff
            bit, base = rows[list(ROLES).index(selector)]
            codes = {}
            ordered = sorted(diff | {bit})
            check(base==state(image,bit),"original selector")
            direct, inv = ROLES[selector]
            codes[direct] = [state(image,i) for i in ordered]
            codes[inv] = [state(image,i)^int(i==bit) for i in ordered]
            codes[key] = [state(new,i) for i in ordered]
            check(len({tuple(v) for v in codes.values()})==3, "selector ambiguity")
            data[z][selector] = dict(positions=ordered, codes=codes)
        shifted = "x3y54z"+z
        shift = locate("x3y54z0")[0]-locate(START+"z0")[0]
        old, original = sample(Path("/test",shifted),"0",0)
        test, changed = sample(Path("/both",shifted),"3",3)
        check(test==old, "different target circuit")
        ce, sr = delta.values()
        check(not ce.intersection(sr) and differences(changed,original)=={i+shift for i in ce|sr},
              "constant composition")
        for selector, target in (("CEMUX","1"),("SRMUX","0")):
            field = data[z][selector]
            check([state(changed,pos+shift) for pos in field["positions"]]==field["codes"][target],
                  "constant value")
    return data


def main():
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    fields = json.loads(Path("/controls.json").read_text())
    table = calibrate(locate,fields)
    with Path("/prepared/constants.json").open("x") as f:
        json.dump(table,f)
    result = {}
    for name in json.loads(Path("/cases.json").read_text()):
        root = Path("/boards")/name
        image = parse((Path("/history")/name).read_bytes(),name.split("/")[0])
        check(parse((root/"td/design.bit").read_bytes(),name.split("/")[0])==image,"old image mismatch")
        instances = slices((root/"td/design.pnl").read_text())
        good, fail, missing = Counter(), Counter(), Counter()
        for site, attrs in instances.items():
            shift = locate(site[:-1]+"0")[0]-locate(START+"z0")[0]
            for key, entry in table[site[-1]].items():
                expected = attrs.get(key)
                if expected not in entry["codes"]:
                    missing[key+"="+str(expected)] += 1
                    continue
                observed = [state(image,p+shift) for p in entry["positions"]]
                counter = good if observed==entry["codes"][expected] else fail
                counter[key+"="+expected] += 1
        result[name] = dict(matched=good, failed=fail, excluded=missing)
    passed = not any(row["failed"] for row in result.values())
    print(json.dumps(dict(local_training=8, unseen_pairs=4, controls=result, passed=passed),indent=2))
    return 0 if passed else 1


if __name__=="__main__":
    raise SystemExit(main())
