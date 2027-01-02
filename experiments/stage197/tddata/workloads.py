"""Recover explicit MSLICE tables from the original offline YADAN images."""
from collections import Counter
from pathlib import Path
import json
import re

if not __package__:
    import frames
    from frames import check
    import check as reference
    import predict

# Evaluate all sixteen rows at once. Only accept the grammar present in
# the reviewed PNL controls, not arbitrary expressions from a design.
ATOMS = {"A": 0xaaaa, "B": 0xcccc, "C": 0xf0f0, "D": 0xff00, "0": 0, "1": 0xffff}


def expression(text):
    check(re.fullmatch(r"\([ABCD01~()+*]+\)", text), "equation")
    result = 0
    for term in text[1:-1].split("+"):
        product = 0xffff
        for token in term.split("*"):
            atom = re.fullmatch(r"~\(([ABCD01])\)", token)
            if atom:
                product &= ~ATOMS[atom[1]]
            else:
                check(token in ATOMS, "equation")
                product &= ATOMS[token]
        result |= product
    return result


def parse(pnl, expected, top):
    header, *instances = pnl.split("\n\tinstance ")
    check(re.findall(r"^design\s+(\w+)$", header, re.M) == [top] and
          all(x in header for x in ("Pnl Version: 2.0", "part eagle_s20;",
                                    "package EG4S20NG88;", "speed NA;")), "design identity")
    sites = {}
    for block in instances:
        body = block.split("\n\t}")[0]
        if "model mslice;" not in body:
            continue
        (x, y, z), = re.findall(r"^\s+location x(\d+)y(\d+)_(\d+);$", body, re.M)
        check(1 <= int(x) <= 39 and int(x) % 8 and 1 <= int(y) <= 70 and z in ("0", "1"),
              "not a logic site")
        site = f"x{x}y{y}z{z}"
        check(site not in sites, "duplicate site")
        mode = re.findall(r"^\s+MODE:(\w+)$", body, re.M)
        fields = re.findall(r"^\s+((?:INIT_)?LUT0)=(.+)$", body, re.M)
        check(len(mode) <= 1 and len(fields) <= 1, "ambiguous declaration")
        value = None
        if fields:
            key, data = fields[0]
            if key == "LUT0":
                value = expression(data)
            else:
                literal = re.fullmatch(r"16'(?:h([A-Fa-f0-9]{4})|b([01]{16}))", data)
                check(literal, "literal")
                value = int(literal[1], 16) if literal[1] else int(literal[2], 2)
        sites[site] = (mode[0] if mode else "no_mode", value)
    check(len(sites) == expected["mslices"] and pnl.count("model lslice;") == expected["lslices"],
          "instance count")
    return sites


def truth(image, rows):
    result = 0
    for i, address in enumerate(rows):
        frame, bit = divmod(address, 3904)
        result |= (image[frame][bit//8] >> (7 - bit % 8) & 1) << i
    return result


def audit():
    import readback
    wires = reference.pads(Path("/package/td.log").read_text(errors="replace"))
    locate = predict.predictor(wires)
    faults, records = [], []
    check(expression("(D*~(C)+~(D)*C)") == 0x0ff0 and expression("(A*B*C*D)") == 0x8000,
          "expression convention")
    faults.append(readback.reject("equation", expression, "(A|B)"))
    for name in json.loads(Path("/cases.json").read_bytes()):
        root = Path("/new")/name
        sample = json.loads((root/"sample.json").read_bytes())
        case = sample["case"]
        check(name == f'{case["design"]}/{case["strategy"]}-{case["seed"]}', "case")
        original = frames.parse((Path("/original")/name).read_bytes(), case["design"])
        current = frames.parse((root/"td/design.bit").read_bytes(), case["design"])
        check(current == original, "primary frame mismatch "+name)
        pnl = (root/"td/design.pnl").read_text()
        expected = sample["route_input"]
        sites = parse(pnl, expected, case["top"])
        counters = Counter()
        modes = {}
        first_bad = None
        for number, (site, (mode, value)) in enumerate(sites.items()):
            mode_counts = modes.setdefault(mode, Counter())
            if value is None:
                mode_counts["undeclared"] += 1
                continue
            actual = truth(original, locate(site))
            former = truth(original, locate(site, former=True))
            mode_counts["compared"] += 1
            if value != actual:
                mode_counts["failed"] += 1
                if not first_bad:
                    first_bad = dict(index=number, mode=mode, first_row=((value ^ actual) &
                                     -(value ^ actual)).bit_length()-1)
            elif former != actual:
                counters["former_mismatch"] += 1
            if value == 0:
                counters["explicit_zero"] += 1
        compared = sum(v["compared"] for v in modes.values())
        check(compared + sum(v["undeclared"] for v in modes.values()) == expected["mslices"], "coverage")
        records.append(dict(name=name, placement=expected, modes=modes, compared=compared,
                            first_bad=first_bad, **counters))
        if name == "yadan_blink/default-1":
            block = next(b for b in pnl.split("\n\tinstance ")[1:]
                         if "model mslice;" in b.split("\n\t}")[0])
            omitted = pnl.replace("\n\tinstance "+block, "", 1)
            repeated = pnl + "\n\tinstance "+block
            faults.extend([readback.reject("instance count", parse, omitted, expected, case["top"]),
                           readback.reject("duplicate site", parse, repeated, expected, case["top"])])
            site = next(k for k, (_, v) in sites.items() if v is not None)
            _, value = sites[site]
            def compare(entry, want):
                check(truth(original, locate(entry)) == want, "contents")
            faults.append(readback.reject("contents", compare, site, value ^ 1))
            wrong = next(k for k, (_, v) in sites.items() if v is not None and v != value)
            faults.append(readback.reject("contents", compare, wrong, value))
            check(parse(pnl, expected, case["top"]) == sites, "restore")
            compare(site, value)
    return dict(controls=records, rejected=faults,
                passed=len(records) == 12 and all(r["compared"] and r["first_bad"] is None for r in records))


def main():
    import argparse
    import os
    from ...evidence_output import save_report
    from ..tdpins.compare import run
    from .__main__ import LABELS
    from .boards import PILOT, OTHERS

    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("history", "pilot", "others", "planes", "package", "training", "out"):
        cli.add_argument("--"+key, required=True, type=Path)
    args = cli.parse_args()
    os.umask(0o077)
    args.out.mkdir()
    here = Path(__file__).resolve().parent
    reader = ["--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
              "--ro-bind", args.package.resolve()/"td.log", "/package/td.log",
              "--ro-bind", args.training.resolve(), "/training", "--chdir", "/tmp"]
    for key, src in dict(sites="sites", check="check", predict="predict", projection="compare",
                         readback="../tdtruth/readback", frames="../td/frames", workloads="workloads").items():
        reader.extend(["--ro-bind", (here/(src+".py")).resolve(), "/"+key+".py"])
    for name in ("first", *(f"plane{i}" for i in range(5))):
        reader.extend(["--ro-bind", (args.planes/name).resolve(), "/planes/"+name])
    for key, obj in (("tables", LABELS), ("cases", PILOT + OTHERS)):
        path = args.out/(key+".json")
        save_report(path, json.dumps(obj)+"\n")
        reader.extend(["--ro-bind", path.resolve(), "/"+path.name])
    for cases, source in ((PILOT, args.pilot), (OTHERS, args.others)):
        for case in cases:
            reader.extend(["--ro-bind", (source/case).resolve(strict=True), "/new/"+case,
                           "--ro-bind", (args.history/case/"td/design.bit").resolve(strict=True),
                           "/original/"+case])
    proc = run([*reader, "/usr/bin/python3", "-SB", "/workloads.py"], args.out/"diagnostics.log")
    save_report(args.out/"report.json", proc.stdout)
    return proc.returncode


if __name__ == "__main__":
    if __package__:
        raise SystemExit(main())
    result = audit()
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["passed"] else 1)
