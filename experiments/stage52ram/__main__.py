"""Recheck a fresh stage39b build against the six stage42ecp inputs."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from ..stage11.flow import MANIFEST, resolve, tools
from ..stage33b.__main__ import digest
from ..stage39b import paths
from ..stage39b.shared import require
from . import CASES, HERE, faults, layout, replay


def references():
    original, hx = (HERE.parent/name/"results.json" for name in ("stage42ecp", "stage39b"))
    rows = {f"{r['depth']}_{r['variant']}": r for r in json.loads(original.read_bytes())["cases"]}
    report = json.loads(hx.read_bytes())
    require(rows.keys() == {k for _, _, k in CASES}, "wrong ECP5 set")
    for depth, variant, key in CASES:
        ecp, ice = rows[key], report["cases"][key]
        require(ecp["source"] == ice["sha256"]["ram."+variant.split("_")[-1]] and
                ecp["fallback"] == ice["trace"] == ice["internal"] == ice["chip"]["trace"],
                f"trace or source drift for {key}")
        require(all(m["status"] == "not_verified" for m in ecp["models"].values()), "revisit DP16KD")
    return rows, report, dict(stage42ecp=digest(original), stage39b=digest(hx))


def summary(row):
    path = row["paths"]
    require(len(path["ram_sink_ps"]) == len(path["launch_sink_ps"]) == 16, "missing register endpoint")
    return dict(LC=row["LC"], pins=row["physical"]["SB_IO"], blocks=row["physical"]["ICESTORM_RAM"],
                ram_sink_ps=max(path["ram_sink_ps"]), launch_sink_ps=max(path["launch_sink_ps"]),
                period_ps=path["period_ps"], bitstream=row["chip"]["sha256"], base=row["trace"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for opt in ("out", "build", "baseline", "forward-sv", "forward-il"):
        parser.add_argument("--"+opt, type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    build, out = args.build.resolve(strict=True), args.out.resolve()
    out.mkdir(parents=True)
    original, prior, sources = references()
    built = json.loads((build/"results.json").read_bytes())
    compilers = {name: path.resolve(strict=True) for name, path in (
        ("default", args.baseline), ("forward_sv", args.forward_sv), ("forward_il", args.forward_il))}
    _, model, versions = tools(out, resolve(MANIFEST))
    versions["sha256"]["cells_sim"] = digest(model)
    hashes = {n: digest(c) for n, c in compilers.items()}
    require(versions == built["tools"] and hashes == built["compilers"], "tool change after rebuild")
    require(dict(built, compilers=prior["compilers"]) == prior, "different stage39b outputs")
    failed = {k: v["LC"] for k, v in built["cases"].items() if v["placement"] == "failed"}
    require(len(failed) == 4 and not any((build/k/"ram.bin").exists() for k in failed), "overcapacity")

    def worker(item):
        depth, variant, key = item
        work, sub = build/key, out/key
        row = built["cases"][key]
        require(digest(work/"ram.bin") == row["chip"]["sha256"] and
                json.loads(json.dumps(paths.report(work))) == row["paths"],
                f"{key} stale route")
        compiler = compilers["default" if variant == "manual_sv" else variant]
        run = replay.execute(work, sub, depth, variant, compiler, model, row)
        require(run["original_masks"] == original[key]["distributed_extra"], "different ECP5 stimuli")
        audit = layout.audit(work, depth)
        errors = faults.observe(work, sub, depth, audit, model)
        print(key, run["cycles"], "cycles,", run["raw_io"]["initial_unknown_bits"],
              "unknown SB_IO bit samples,", len(errors)-1, "faults caught", flush=True)
        return key, dict(source=original[key]["source"], hx=summary(row), layout=audit, extra=run, faults=errors)

    with ThreadPoolExecutor(args.jobs) as pool:
        cases = dict(pool.map(worker, CASES))
    require(hashes == {n: digest(c) for n,c in compilers.items()}, "compiler changed")
    report = dict(sources=sources, tools=versions, compilers=hashes, overcapacity=failed, cases=cases)
    (out/"results.json").write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")
    if args.compare:
        archive = json.loads((HERE/"results.json").read_bytes())
        print("different compiler hashes", [k for k,v in hashes.items() if archive["compilers"][k] != v])
        require(dict(archive, compilers=hashes) == report, "different HX1K evidence")


if __name__ == "__main__":
    main()
