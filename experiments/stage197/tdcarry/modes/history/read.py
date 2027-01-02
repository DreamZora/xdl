"""Read only explicitly declared LSLICE selections, never infer codes from test images."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import re

import check as reference
from feedback import corrupt
from frames import FRAMES, WIDTH, check, mutants, parse
from pins import at
from predict import predictor
from readback import reject

SELECT = ("MODE", "DEMUX0", "DEMUX1", "CMIMUX0", "CMIMUX1",
          "LSFMUX0", "LSFMUX1", "LSFXMUX0", "LSFXMUX1")
TOPS = {"hand_blink": "yadan_blink", "yadan_blink": "yadan_blink", "yadan_monitor": "yadan_monitor"}


def distinct(items):
    check(len(dict(items)) == len(items), "duplicate key")
    return dict(items)


def codebook(raw):
    check(isinstance(raw, dict) and raw and raw.keys() <= {"2", "3"}, "L slice numbers")
    for fields in raw.values():
        check(isinstance(fields, dict) and fields.keys() <= set(SELECT), "unknown selector")
        for choices in fields.values():
            check(isinstance(choices, dict), "invalid options")
            for option, code in choices.items():
                check(re.fullmatch(r"\w+", option) and isinstance(code, list), "invalid option")
                used = set()
                for offset, bit in code:
                    check(type(offset) is int and bit in (0, 1), "invalid control bit")
                    check(offset not in used, "duplicate offset")
                    used.add(offset)
    return raw


def placement(text, counts, top):
    header, *instances = text.split("\n\tinstance ")
    check(re.findall(r"^design\s+(\w+)$", header, re.M) == [top] and
          all(s in header for s in ("Pnl Version: 2.0", "part eagle_s20;", "package EG4S20NG88;",
                                    "speed NA;")), "design identity")
    seen = set()
    slices = []
    for instance in instances:
        body = instance.split("\n\t}")[0]
        if "model lslice;" not in body:
            continue
        (x, y, z), = re.findall(r"^\s+location x(\d+)y(\d+)_(\d+);$", body, re.M)
        check(1 <= int(x) <= 39 and int(x) % 8 and 1 <= int(y) <= 70 and z in ("2", "3"),
              "wrong L position")
        check((x, y, z) not in seen, "duplicate L position")
        seen.add((x, y, z))
        attrs = distinct([(k, v) for k, v in re.findall(r"^\s+(\w+)[:=](.+)$", body, re.M) if k in SELECT])
        check(all(re.fullmatch(r"\w+", value) for value in attrs.values()), "invalid selector value")
        slices.append((f"x{x}y{y}", z, attrs))
    check(len(slices) == counts["lslices"] == text.count("model lslice;"), "L instance count")
    return slices


def source(case):
    root = Path("/archive", case)
    stats = json.loads((root/"sample.json").read_bytes())
    design, preset = case.split("/")
    strategy, seed = preset.split("-")
    target = dict(design=design, strategy=strategy, seed=int(seed), top=TOPS[design],
                  device="EG4S20NG88", grade="NA")
    check(stats["build"] == "6.2.3.218141" and target.items() <= stats["case"].items()
          and stats["steps"][0]["exit_code"] == 0, "wrong TD sample")
    raw = (root/"td/design.bit").read_bytes()
    check(len(raw) == stats["image_bytes"], "changed image size")
    text = (root/"td/design.pnl").read_text()
    return raw, parse(raw, design), placement(text, stats["route_input"], TOPS[design])


def read(image, base, code):
    check(all(0 <= base+offset < FRAMES*WIDTH*8 for offset, _ in code), "selector bounds")
    return [at(image, base+offset) for offset, _ in code]


def compatible(image, base, choices):
    return [name for name, code in choices.items()
            if code and read(image, base, code) == [bit for _, bit in code]]


def measure(image, base, code, owners):
    for actual, (offset, expected) in zip(read(image, base, code), code, strict=True):
        address = base+offset
        owners[address].add(expected)
        yield address, actual, expected, len(owners[address]) > 1


def verify(image, base, code, owners):
    for _, actual, expected, conflict in measure(image, base, code, owners):
        check(not conflict, "selector conflict")
        check(actual == expected, "selector mismatch")


def faults(raw, image, base, code):
    offset, bit = code[0]
    bad = corrupt(raw, [base+offset])
    label, altered = next(mutants(raw))
    check(label == "f0.value", "wrong device control")
    names = [
        reject("f0.value", parse, altered, "yadan_blink"),
        reject("selector mismatch", verify, bad, base, code, defaultdict(set)),
        reject("duplicate offset", codebook, {"2": {"MODE": {"LOGIC": code + code[:1]}}}),
    ]
    owners = defaultdict(set)
    verify(image, base, code, owners)
    names.append(reject("selector conflict", verify, image, base, [(offset, 1-bit)], owners))
    check(len(compatible(image, base, {"a": code, "b": code})) == 2, "ambiguous selector")
    check(not compatible(image, base, {"unknown": []}), "empty code interpreted")
    verify(parse(raw, "yadan_blink"), base, code, defaultdict(set))
    return dict(rejected=names, ambiguity=True, empty_skipped=True, restored=True)


def inspect(cases, codes, locate, details):
    totals = Counter()
    per_option = defaultdict(Counter)
    modes = defaultdict(Counter)
    coverage = Counter()
    first = {}
    locations = defaultdict(set)
    columns = set()
    fields = defaultdict(Counter)
    diagnostics = None
    for case in cases:
        raw, image, slices = source(case)
        totals["layouts"] += 1
        totals["slices"] += len(slices)
        owners = defaultdict(set)
        counts = Counter()
        for index, (tile, z, attrs) in enumerate(slices):
            columns.add(tile.split("y")[0])
            mode = attrs.get("MODE", "undeclared")
            summary = modes[mode]
            summary["slices"] += 1
            origin = locate(tile+"z0")[0]
            controls = codes.get(z, {})
            for key in SELECT:
                if key not in attrs:
                    coverage["undeclared"] += 1
                    fields[key]["undeclared"] += 1
                    continue
                fields[key]["declared"] += 1
                option = attrs[key]
                item = f"{key}:{option}"
                row = per_option[item]
                row["declared"] += 1
                if key not in controls:
                    coverage["no_field"] += 1
                    row["no_field"] += 1
                    continue
                choices = controls[key]
                if option not in choices:
                    coverage["no_option"] += 1
                    row["no_option"] += 1
                    continue
                code = choices[option]
                if not code:
                    coverage["empty_code"] += 1
                    row["empty_code"] += 1
                    continue
                coverage["compared"] += 1
                row["compared"] += 1
                locations[item].add((tile, z))
                summary["compared"] += 1
                fields[key]["compared"] += 1
                totals["values"] += len(code)
                row["values"] += len(code)
                summary["values"] += len(code)
                mismatch = False
                for addr, actual, expected, conflict in measure(image, origin, code, owners):
                    counts[addr] += 1
                    if actual != expected or conflict:
                        first.setdefault(item, dict(case=case, instance=index, mode=mode))
                        details.write(json.dumps(dict(case=case, tile=tile, z=z, control=item, address=addr,
                                                      actual=actual, expected=expected,
                                                      conflict=conflict))+"\n")
                    if actual != expected:
                        mismatch = True
                        row["wrong_bits"] += 1
                        totals["wrong_bits"] += 1
                        summary["wrong_bits"] += 1
                if mismatch:
                    row["wrong_selections"] += 1
                    continue
                if len(compatible(image, origin, choices)) > 1:
                    row["ambiguous"] += 1
                    totals["ambiguous"] += 1
                if diagnostics is None and not case.startswith("yadan_monitor/"):
                    diagnostics = faults(raw, image, origin, code)
        totals["distinct_bits"] += len(owners)
        totals["shared_bits"] += sum(len(owners[a]) == 1 and n > 1 for a, n in counts.items())
        totals["conflicts"] += sum(len(bits) > 1 for bits in owners.values())
    for item, row in per_option.items():
        row["positions"] = len(locations[item])
    totals["columns"] = len(columns)
    check(sum(coverage.values()) == totals["slices"] * len(SELECT), "lost declaration")
    check(all(c["declared"]+c["undeclared"] == totals["slices"] for c in fields.values()),
          "incomplete control census")
    check(totals["values"] and diagnostics, "no tested selection")
    totals.setdefault("wrong_bits", 0)
    totals.setdefault("ambiguous", 0)
    return dict(totals=totals, coverage=coverage, fields=fields,
                options=per_option, modes=modes, first=first, faults=diagnostics,
                consistent=not totals["wrong_bits"] and not totals["conflicts"])


def main():
    coords = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    codes = codebook(json.loads(Path("/controls.json").read_bytes(), object_pairs_hook=distinct))
    cases = json.loads(Path("/cases.json").read_bytes())
    with Path("/private/errors.jsonl").open("x") as details:
        report = inspect(cases, codes, coords, details)
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
