"""Compare complete words and report ambiguous controls instead of choosing a first match."""
from collections import Counter, defaultdict
from itertools import product
from pathlib import Path
import json

from frames import parse, check, Difference
from pins import at
from whole import projection, flip, PAYLOAD_BITS, reject


def read(name):
    return json.loads(Path("/data",name+".json").read_bytes())


def decode(fields, level):
    values = {}
    for key, options in fields.items():
        matches = [mode for mode,pairs in options.items() if all(level(p) == v for p,v in pairs)]
        check(matches, "unknown "+key)
        values[key] = matches
    return values


def settings(requested, registers):
    owners = defaultdict(set)
    values = {}
    for name,r in registers.items():
        pairs = requested[r["q"]]
        for p,v in pairs:
            owners[p].add(r["q"])
            check(values.setdefault(p,v)==v, "opposing writes")
    report = json.loads(Path("/native/report.json").read_bytes())
    layout = json.loads(Path("/native/layout.json").read_bytes())
    sites = report["device_bindings"]["sites"]
    bound = set()
    for i in layout["sites"]:
        record = sites[i]
        for w in record["writes"]:
            p = w["bit"]
            if p in values:
                check(p not in bound and values[p]==w["value"] and
                      owners[p].intersection(record["pins"].values()), "wrong physical owner")
                bound.add(p)
    check(bound == values.keys(), "missing settings")
    return values


def events(actual, wanted):
    # Independent specification for the asynchronous rising-edge circuits in this layout.
    rows = 0
    for old, data, before, now, rst, en in product((0,1), repeat=6):
        reset = rst ^ (wanted["SRMUX"]=="INV")
        capture = not before and now and (en or wanted["CEMUX"]=="1")
        expected = int(wanted["REGSET"]=="SET") if reset else data if capture else old
        edge = before != now and now == (actual["CLKMUX"]=="CLK")
        gate = {"CE":en, "INV":1-en, "1":1}[actual["CEMUX"]]
        clear = {"INV":1-rst,"SR":rst,"RST":rst,"0":0}[actual["SRMUX"]]
        result = old
        if edge and gate:
            result = data
        if clear and (edge or actual["SRMODE"]=="ASYNC"):
            result = int(actual["REGSET"]=="SET")
        check(result == expected, "sampling mismatch")
        rows += 1
    return rows


def verify_values(values, word):
    check(all((word >> (PAYLOAD_BITS-1-p)) & 1 == v for p,v in values.items()), "wrong state field")


def main():
    book = read("book")
    cases = book["registers"] | {"pad":book["pad"]}
    expected = read("choices")
    image = parse(Path("/target.bit").read_bytes(), "yadan_monitor")
    raw = Path("/native/image.bit").read_bytes()
    native = projection(raw)
    values = settings(read("extra")["sites"], book["registers"])
    verify_values(values, native)
    verify_values(values, int.from_bytes(b"".join(image),"big"))
    ambiguous = Counter()
    tested = points = 0
    changed = {}
    all_positions = set()
    for name, r in cases.items():
        actual = decode(r["fields"], lambda p:at(image,p))
        check(actual == decode(r["fields"], lambda p:native >> (PAYLOAD_BITS-1-p) & 1), "native decode")
        wanted = expected[name]
        for key, choices in actual.items():
            check(wanted[key] in choices, "incorrect control")
            if len(choices)>1:
                ambiguous[key] += 1
            for p,v in r["fields"][key][wanted[key]]:
                if p in values:
                    changed.setdefault(key,p)
                all_positions.add(p)
        if all(len(choices)==1 for choices in actual.values()):
            tested += 1
            points += events({k:v[0] for k,v in actual.items()},wanted)
    failures = []
    for key,p in changed.items():
        reject("wrong state field", verify_values, values, projection(flip(raw,p)))
        failures.append(key)
    verify_values(values, projection(raw))
    print(json.dumps(dict(private_fields=len(values), with_clock_pad=len(all_positions), states=len(cases),
                          events=points, unambiguous=tested, aliases=ambiguous, rejected=failures),indent=2))


if __name__ == "__main__":
    main()
