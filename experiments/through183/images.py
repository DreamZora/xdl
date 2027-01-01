"""Compare isolated physical producers with the independently decoded audit design."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.evidence import read_json
from experiments.evidence_output import new_report, save_report
from experiments.stage183.physical import native_images as native

# The independent decoders consumed these exact images before the subsequent
# timing refinement. Its physical audit separately checked byte identity.
RECEIPTS = "01623d1bc6486cb121a1ab1f021a69780119ef03a92dc5497ac2506b7ca2ec39"
FILES = ("image.bit", "circuit.json", "layout.json", "report.json")


def verify(part, builds, work):
    records = read_json(RECEIPTS, f"experiments/stage183/evidence/53146820671/{part}/implementations.json")
    original = {(r["variant"], r["seed"]): r for r in records["runs"]}
    cases = []
    for exe in builds.values():
        native.rejects(exe, part)
    for seed in (1, 7, 41):
        for variant in native.VARIANTS:
            expected = original[variant, seed]
            products = []
            for name, exe in builds.items():
                path = work / name / str(seed) / variant
                native.produce(exe, part, path, seed)
                products.append({f: (path / "chip" / f).read_bytes() for f in FILES})
            native.require(products[0] == products[1], (part, seed, variant, "builds disagree"))
            report = json.loads(products[0]["report.json"])
            for field in ("image_sha256", "layout_sha256", "circuit_sha256", "pins", "resources", "sources"):
                native.require(report[field] == expected[field], (part, seed, variant, field))
            cases.append(dict(seed=seed, variant=variant, bytes=len(products[0]["image.bit"]),
                              image=report["image_sha256"], device=report["revision"]))
        for name in builds:
            native.compare(work / name / str(seed))
    return cases


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("default", type=Path)
    parser.add_argument("static", type=Path)
    parser.add_argument("out", type=new_report)
    args = parser.parse_args()
    root = Path(os.environ["DATA_ROOT"])
    results = {}
    for part in native.TARGETS:
        family = "ice40" if part == "hx8k" else "gatemate"
        os.environ["DATA_ROOT"] = str(root / family)
        with TemporaryDirectory() as tmp:
            results[part] = verify(part, {"ordinary": args.default, "static": args.static}, Path(tmp))
    save_report(args.out, json.dumps(dict(revision=os.environ["GITHUB_SHA"], receipts=RECEIPTS,
                                          matched=FILES, cases=results), indent=2) + "\n")
