"""Measure RAM forwarding, preserve physical failures, or replay archived bits."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
import json
from pathlib import Path

from ..stage11.flow import MANIFEST, resolve, tools
from ..stage33b.__main__ import digest, run
from . import flow, paths
from .shared import DEPTHS, HERE, VARIANTS, design, prepare, require


def tasks():
    return [(depth, variant, f"{depth}_{variant}") for depth in reversed(DEPTHS)
            for variant in VARIANTS]


def faults(out, depth, compiler):
    result = {}
    work = out/f"fault_{depth}"
    work.mkdir()
    prepare(work, depth)
    source = design(depth, False)
    changes = [("early", "drive delayed = sink", "drive delayed = value", 2, "delayed"),
               ("old", "read_new", "read_old", depth+5, "q")]
    for name, old, new, step, signal in changes:
        (work/"Ram.xum").write_text(source.replace(old, new))
        run(work, compiler, "Ram.xum", "--image", "DATA=data.hex", "--sim", "checks.jsonl",
            log=name+".err", status=1)
        line = (work/(name+".err")).read_text().splitlines()[0]
        require(f"E_MISMATCH: sample {step} phase=after signal={signal} " in line, line)
        result[name] = line
    return result


def finish(out, compilers, versions, model):
    packed = out/"bits"
    packed.mkdir()
    cases = {}
    for depth, variant, name in tasks():
        work = out/name
        row = json.loads((work/"result.json").read_bytes())
        cases[name] = row
        require(row["placement"] == ("failed" if depth > 8 and variant.startswith("default") else "routed"),
                f"{name}: inspect changed placement result")
        if row["placement"] == "routed":
            row["paths"] = paths.report(work)
            row["internal"] = flow.internal(work, depth, model, row)
            raw = (work/"ram.bin").read_bytes()
            (packed/f"{name}.bin.gz").write_bytes(gzip.compress(raw, mtime=0))
            print(name, row["LC"], "LC, slowest read to capture",
                  max(row["paths"]["launch_sink_ps"]), "ps")
        else:
            print(name, row["LC"], "LC, placement failed")
    for depth in DEPTHS:
        rows = [cases[f"{depth}_{variant}"] for variant in VARIANTS]
        require(all(row["trace"] == rows[0]["trace"] for row in rows), "different q/delayed traces")
        for key in ("data.hex", "pins.pcf", "bench.sv", "checks.jsonl", "stimulus.txt"):
            require(len({row["sha256"][key] for row in rows}) == 1, f"changed {key}")
        require(len({row["sha256"]["Ram.xum"] for row in rows}) == 2, "changed source count")
        for i, fmt in ((0, "sv"), (1, "il")):
            key = "ram."+fmt
            require(rows[i]["sha256"][key] != rows[i+3]["sha256"][key], f"inactive {fmt} flag")
    negative = {str(d): faults(out, d, compilers["default"]) for d in DEPTHS}
    return dict(cases=cases, tools=versions, compilers={k: digest(v) for k,v in compilers.items()},
                faults=negative)


def rebuild(args, out):
    compilers = {k: p.resolve(strict=True) for k,p in (
        ("default", args.baseline), ("forward_sv", args.forward_sv), ("forward_il", args.forward_il))}
    hashes = {k: digest(v) for k,v in compilers.items()}
    base, model, versions = tools(out, resolve(MANIFEST))
    versions["sha256"]["cells_sim"] = digest(model)

    def worker(task):
        depth, variant, name = task
        work = out/name
        row = flow.build(work, depth, variant, compilers, base, model)
        (work/"result.json").write_text(json.dumps(row)+"\n")
        print(name, row["placement"], flush=True)

    with ThreadPoolExecutor(args.jobs) as pool:
        list(pool.map(worker, tasks()))
    report = finish(out, compilers, versions, model)
    require(report["compilers"] == hashes, "compiler changed")
    (out/"results.json").write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")
    if args.compare:
        archived = json.loads((HERE/"results.json").read_bytes())
        print("compiler hash differences", [k for k in hashes if archived["compilers"][k] != hashes[k]])
        archived.pop("compilers")
        report.pop("compilers")
        require(archived == json.loads(json.dumps(report)), "different device report")


def replay(out, model):
    prior = json.loads((HERE/"results.json").read_bytes())
    require(digest(model) == prior["tools"]["sha256"]["cells_sim"], "different model")
    for depth, variant, name in tasks():
        case = prior["cases"][name]
        if case["placement"] == "failed":
            continue
        work = out/name
        work.mkdir()
        prepare(work, depth, variant == "manual_sv")
        flow.pinout(work, depth)
        for file in ("bench.sv", "stimulus.txt", "pins.pcf"):
            require(digest(work/file) == case["sha256"][file], f"different {file}")
        (work/"ram.bin").write_bytes(gzip.decompress((HERE/"bits"/f"{name}.bin.gz").read_bytes()))
        require(digest(work/"ram.bin") == case["chip"]["sha256"], "different bitstream")
        chip = flow.decode(work, depth, model, case["mapped"].get("SB_RAM40_4K", 0))
        require(chip == case["chip"], "different decoded result")
        print(name, chip["trace"]["observations"], "pairs")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--replay", type=Path, metavar="CELLS_SIM")
    parser.add_argument("--baseline", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--forward-sv", type=Path)
    parser.add_argument("--forward-il", type=Path)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    if args.replay and args.compare:
        parser.error("choose replay or full comparison")
    if not args.replay and not (args.forward_sv and args.forward_il):
        parser.error("rebuilding needs --forward-sv and --forward-il")
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    if args.replay:
        replay(out, args.replay.resolve(strict=True))
    else:
        rebuild(args, out)


if __name__ == "__main__":
    main()
