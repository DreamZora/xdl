"""Compare actual capture sites for edits with equal counts and changed path delays."""
import argparse
from collections import Counter
import json
from pathlib import Path

from ..stage39ecp.flow import top
from . import HERE, digest, require
from .audit import compare_rebuild


def captures(chip, hx):
    cells = chip["cells"]
    if hx:
        bits = [cells[f"delayed[{i}]$sb_io"]["connections"]["D_OUT_0"][0] for i in range(16)]
        kind, port = "ICESTORM_LC", "O"
    else:
        bits = chip["ports"]["delayed"]["bits"]
        kind, port = "TRELLIS_FF", "Q"
    sites = {c["connections"][port][0]: c["attributes"]["NEXTPNR_BEL"] for c in cells.values()
             if c["type"] == kind and c["connections"].get(port)}
    result = [sites[bit] for bit in bits]
    require(len(result) == len(set(result)) == 16, "missing capture sites")
    return result


def compare(base, old, new, target):
    hx = target == "hx1k"
    ports, logic = [], []
    for r in (old, new):
        work = base/f"{r['depth']}-{r['variant']}-{r['image']}"
        require(json.loads((work/"case.json").read_bytes()) == r, "wrong implementation")
        require(digest(work/"data.hex") == r["image_sha256"] and
                digest(work/("ram."+r["variant"].split("_")[1])) == r["output_sha256"], "stale input")
        ports.append(captures(top(work/("routed.json" if hx else target+".routed.json"), "top"), hx))
        logic.append(top(work/("mapped.json" if hx else target+".json"))["cells"])
    names = logic[0].keys() & logic[1].keys()
    changed = Counter()
    for n in names:
        a, b = logic[0][n], logic[1][n]
        if a["type"] == b["type"] and a["parameters"] != b["parameters"]:
            changed[a["type"]] += 1
    before, after = (r["targets"][target]["sink_ps"] for r in (old, new))
    return dict(changed_parameters=dict(changed), moved=sum(p != q for p, q in zip(*ports, strict=True)),
                paths={str(i): [p, q] for i, (p, q) in enumerate(zip(before, after)) if p != q})


def summary(base):
    report = json.loads((base/"results.json").read_bytes())
    compare_rebuild(report, json.loads((HERE/"results.json").read_bytes()))
    cases = {(r["depth"], r["variant"], r["image"]): r for r in report["cases"]}
    probes = [(8, variant, "hx1k") for variant in ("default_sv", "default_il", "manual_sv")]
    probes.append((256, "forward_il", "ecp5_nobram"))
    return {f"{d}/{v}/{t}": compare(base, cases[d, v, "original"], cases[d, v, "edited"], t)
            for d, v, t in probes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    result = summary(args.base)
    print(json.dumps(result, indent=2, sort_keys=True))
    if args.compare:
        require(result == json.loads((HERE/"placement.json").read_bytes()), "different placement")


if __name__ == "__main__":
    main()
