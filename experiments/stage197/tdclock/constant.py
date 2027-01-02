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


def calibration(site, folders):
    base, original = sample(Path(folders[0],site),"0",0)
    images = [original]
    deltas = []
    for index, folder in enumerate(folders[1:],1):
        current, image = sample(Path(folder,site),str(index),index)
        check(current == base, "different circuit")
        images.append(image)
        deltas.append(differences(image,original))
    return images, deltas


def calibrate(locate, fields):
    data, trials = {}, {}
    anchor = locate(START+"z0")[0]
    offset = locate("x3y54z0")[0]-anchor
    displacement = locate("x38y4z0")[0]-anchor
    for z, rows in fields.items():
        a, change = calibration(START+"z"+z, ("/first","/constant","/constant","/complete"))
        b, other = calibration("x3y54z"+z, ("/test","/complete","/complete","/both"))
        for delta in (change,other):
            check(not delta[0].intersection(delta[1]) and delta[2]==delta[0]|delta[1],"local combination")
        trials[z] = dict(first=[len(d) for d in change],second=[len(d) for d in other],
                         wrong_positions=len(change[2] ^ {i-offset for i in other[2]}))
        data[z] = {}
        for n, selector, key in ((1,"CEMUX","1"),(2,"SRMUX","0")):
            common = change[n-1].intersection(i-offset for i in other[n-1])
            bit, base = rows[list(ROLES).index(selector)]
            check(base==state(a[0],bit),"original selector")
            ordered = sorted(common | {bit})
            direct, inv = ROLES[selector]
            codes = {direct:[state(a[0],i) for i in ordered],
                     inv:[state(a[0],i)^int(i==bit) for i in ordered],
                     key:[state(a[n],i) for i in ordered]}
            check(len({tuple(v) for v in codes.values()})==3,"selector ambiguity")
            data[z][selector] = dict(positions=ordered,codes=codes)
        images, deltas = calibration("x38y4z"+z, ("/test","/third","/third","/third"))
        trials[z]["third"] = [len(d) for d in deltas]
        uncovered = []
        failures = []
        for n in range(4):
            predicted = set()
            for flag, selector, key in ((1,"CEMUX","1"),(2,"SRMUX","0")):
                entry = data[z][selector]
                want = entry["codes"][key if n & flag else ROLES[selector][0]]
                actual = [state(images[n],pos+displacement) for pos in entry["positions"]]
                if actual != want:
                    failures.append([n,selector])
                predicted.update(p+displacement for p,w,v in zip(entry["positions"],want,
                                 entry["codes"][ROLES[selector][0]],strict=True) if w!=v)
            if n:
                uncovered.append(len(deltas[n-1] ^ predicted))
        trials[z].update(extras=uncovered, failures=failures)
    return data, trials


def main():
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    fields = json.loads(Path("/controls.json").read_text())
    table, trials = calibrate(locate,fields)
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
    passed = not any(t['failures'] for t in trials.values()) and not any(row["failed"] for row in result.values())
    print(json.dumps(dict(trials=trials, controls=result, passed=passed),indent=2))
    return 0 if passed else 1



def crossed():
    table = json.loads(Path("/codes.json").read_text())
    controls = json.loads(Path("/controls.json").read_text())
    decisions = {}
    for z in "0123":
        site = START+"z"+z
        ref, orig = sample(Path("/first",site),"0",0)
        test, _ = sample(Path("/cross",site),"0",0)
        for letter, target, pad in (("c","ce",0),("d","sr",1)):
            def path(pnl):
                return pnl.split("\n\tnet "+letter+"_dup_1\n")[1].split("\n\t}")[0]
            before = path(ref[0])
            after = path(test[0])
            check(f"x0y56.pad[{1-pad}].di," in before and f"x0y56.pad[{pad}].di," in after
                  and f"{site[:-2]}.slice[{z}].{target};" in after, "not crossed")
        images, deltas = calibration(site, ("/cross",)*4)
        wrong, single = [], []
        for n,image in enumerate(images):
            for bit, key, const in ((1,"CEMUX","1"),(2,"SRMUX","0")):
                entry = table[z][key]
                value = [state(image,i) for i in entry["positions"]]
                if value != entry["codes"][const if bit&n else ROLES[key][0]]:
                    wrong.append([n,key])
            for i,(at,baseline) in enumerate(controls[z]):
                if (i==3 and n&1) or (i==2 and n&2):
                    continue
                if state(image,at)!=baseline:
                    single.append([n,i])
        decisions[z] = dict(changes=[len(d) for d in deltas], wrong=wrong,
                            moved=len(differences(images[0],orig)), original_field_error=single)
    return decisions


if __name__=="__main__":
    if Path("/cross").exists():
        print(json.dumps(crossed(),indent=2))
    else:
        raise SystemExit(main())
