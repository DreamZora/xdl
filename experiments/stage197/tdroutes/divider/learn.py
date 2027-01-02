"""Fit predecessor codes on frozen offsets, then cross-check other archived layouts."""
from collections import Counter, defaultdict
import json
from pathlib import Path

import gaps
from coverage import records
from frames import check, parse
from pins import at
from readback import reject


def compare(actual, candidate):
    check(actual == candidate, "selector mismatch")


def count(data, files, profiles, locate, report):
    """Count all eligible occurrences, not just one example per source."""
    known, unknown, inconsistent = Counter(), defaultdict(list), []
    control = None
    offsets = {name:sorted(next(iter(choices.values()))) for name, choices in profiles.items()}
    check(sum(map(len, offsets.values())) == 1042, "previous positions")
    for index, case in enumerate(files):
        image = parse((data/case).read_bytes(), case.split("/")[0])
        for x, y, name, source in records(case, known):
            if name not in offsets:
                known["no_field"] += 1
                continue
            base = locate(f"x{x}y{y}z0")[0]
            addresses = offsets[name]
            code = tuple(at(image, base+k) for k in addresses)
            if source not in profiles[name]:
                unknown[name,source].append((index,(x,y),code))
                known["other"] += 1
                continue
            expected = tuple(profiles[name][source][p] for p in addresses)
            known["checked"] += 1
            known["checked_bits"] += len(code)
            if expected != code:
                inconsistent.append((case,name))
            if control is None and len(code) > 1:
                control = reject("selector mismatch", compare, (1-code[0],*code[1:]), expected)
                compare(code, expected)
    report.update(layouts=len(files), contacts=known, old_mismatch=len(inconsistent), fault=control)
    check(not inconsistent and control is not None, "unexpected change in original field")
    return unknown


def stable(rows, minimum):
    if len({code for _,_,code in rows}) != 1:
        return "contradiction" if rows else "absent"
    if len({site for _,site,_ in rows}) < minimum or len({case for case,_,_ in rows}) < 2:
        return "insufficient"
    return "repeated"


def save(name, records):
    with Path("/out",name).open("x") as file:
        json.dump(records, file)


def learn(report):
    profiles, locate = gaps.install()
    files = json.loads(Path("/files.json").read_text())
    review = Path("/candidate.json").exists()
    check(len(files) == len(set(files)) == (72 if review else 108), "layout count")
    unknown = count(Path("/images"), files, profiles, locate, report)
    outcomes = report["outcomes"] = Counter()
    selected = []
    if not review:
        for (name,source), samples in sorted(unknown.items()):
            reason = stable(samples, 3)
            outcomes[reason] += 1
            if reason == "repeated":
                selected.append([name,source,samples[0][2]])
        save("candidate.json", dict(files=files, selected=selected))
        return
    original = json.loads(Path("/candidate.json").read_bytes())
    check(not set(files).intersection(original["files"]) and len(original["files"]) == 108, "layout overlap")
    report["previous"] = len(original["selected"])
    verified = Counter()
    for name,source,code in original["selected"]:
        choices = profiles[name]
        key = tuple(source)
        check(key not in choices, "retrained previous source")
        samples = unknown[name,key]
        reason = stable(samples, 2)
        if any(row != tuple(code) for _,_,row in samples):
            reason = "mismatch"
        outcomes[reason] += 1
        if reason == "repeated":
            selected.append([name,source,code])
            verified["contacts"] += len(samples)
            verified["bits"] += len(samples)*len(code)
    report["verified"] = verified
    save("extended.json", selected)


def extend(profiles):
    for name,source,code in json.loads(Path("/extended.json").read_bytes()):
        offsets = sorted(next(iter(profiles[name].values())))
        check(tuple(source) not in profiles[name] and set(code) <= {0,1}, "bad additional code")
        profiles[name][tuple(source)] = dict(zip(offsets, code, strict=True))


if __name__ == "__main__":
    report = {}
    try:
        learn(report)
    finally:
        print(json.dumps(report,indent=2))
