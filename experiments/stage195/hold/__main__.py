"""Compare legal seed choices without characterizing the missing IOES arc."""
from argparse import ArgumentParser
from itertools import product
import os
from pathlib import Path
import subprocess
import sys
import traceback

from experiments.evidence_output import save_report
from experiments.stage189.coverage import cells, gm_systems, links, sta
from experiments.stage189.coverage.__main__ import load, read
from experiments.stage189.coverage.links import require
from experiments.stage195.systems.__main__ import PARTS, run, save
from . import feedback

BASE = (1, 7, 41)
EXTRA = (2, 3, 4, 5, 6, 8, 9, 10, 11)
GROUPS = tuple(product(("toll", "alarm"), ("default", "hand")))
CORNERS = ("best_spd", "worst_spd")


def inputs(row):
    return {p.name: p.read_bytes() for p in (row / "input").iterdir()}


def score(record, design):
    gap = record.get("feedback")
    limits = []
    known = {}
    require(set(record["corners"]) == set(CORNERS), "corner inventory")
    for name, view in record["corners"].items():
        known[name] = {}
        for kind, count in (("internal", 4), ("outputs", 5)):
            rows = view[kind]
            require(len(rows) == count, (name, kind))
            for check in ("setup_ps", "hold_ps"):
                values = [r[check] for r in rows if r[check] is not None]
                require(len(values) == count - int(bool(gap) and kind == "outputs"), (name, kind, check))
                margin = min(values)
                require(margin >= 0, (name, kind, check, margin))
                known[name][kind + "_" + check] = margin
        limits.extend((name, group) for group in view["ioes_conditions"])
    corner, worst = max(limits, key=lambda item: item[1]["minimum_required_ps"])
    path = max(worst["paths"], key=lambda p: p["minimum_required_ps"])
    low = worst["minimum_required_ps"]
    high = min(group["maximum_allowed_ps"] for _, group in limits)
    return dict(seed=record["seed"], image_sha256=record["image_sha256"], known=known,
                sites=record["sites"], status="incomplete" if gap else "compared", feedback=gap,
                groups=len(limits), positive=sum(g["minimum_required_ps"] > 0 for _, g in limits),
                lower_ps=low, upper_ps=high, allows_zero=low <= 0 <= high,
                worst=dict(corner=corner, bit=worst["bit"], path=path,
                           source=design[path["source"]]["name"], sink=design[path["to"]]["name"]))


def comparison(rows):
    def best(seeds):
        return min((rows[s] for s in seeds if rows[s]["status"] == "compared"),
                   key=lambda r: (r["lower_ps"], -r["upper_ps"], r["seed"]))

    before, after = best(BASE), best(EXTRA)
    require(set(rows) == set(BASE + EXTRA), "incomplete seed inventory")
    return dict(baseline=before["seed"], candidate=after["seed"], best=best(BASE + EXTRA)["seed"],
                incomplete=[s for s in rows if rows[s]["status"] == "incomplete"],
                reduction_ps=before["lower_ps"] - after["lower_ps"],
                allows_zero=[s for s in rows if rows[s]["status"] == "compared" and rows[s]["allows_zero"]],
                samples=list(rows.values()))


def main():
    parser = ArgumentParser(description=__doc__)
    for key in ("xumi", "baseline", "coverage", "out"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    out = args.out.absolute()
    out.mkdir()
    revision = os.environ["GITHUB_SHA"]
    data = Path(os.environ["DATA_ROOT"]) / PARTS["gatemate"]
    device = read(data / "device.json")
    old = read(args.coverage)
    require(old["revision"] == revision and old["scope"] == "systems195"
            and len(old["runs"]) == 12, "wrong baseline")
    references, scores = {}, {}
    for record, report, layout, design, sites, path in gm_systems.projects(args.baseline, device):
        top, variant, seed = record["case"], record["variant"], record["seed"]
        key = top, variant
        if seed == 1:
            references[key] = inputs(path.parent), report
            scores[key] = {}
        files, ref = references[key]
        require(inputs(path.parent) == files and report["constraints"] == ref["constraints"]
                and report["circuit_sha256"] == ref["circuit_sha256"], "baseline changed")
        timed, = (r for r in old["runs"] if all(r[k] == v for k, v in record.items()))
        scores[key][seed] = score(timed, design)

    deliveries, failed = [], []
    for top, variant in GROUPS:
        files, ref = references[top, variant]
        for seed in EXTRA:
            row = out / f"{top}-2" / str(seed) / variant
            row.mkdir(parents=True)
            print(row.relative_to(out), flush=True)
            try:
                result = run(args.xumi, "gatemate", data, row, top, seed, 2)
                save(row / "result.json", result)
                record, report, layout, design, sites = load(row / "chip", device, top, seed)
                require(result["status"] == "replayed" and result["cycles"] == 187
                        and result["observations"] == 373 and result["graph"]["image_sha256"]
                        == record["image_sha256"], "missing replay")
                require(inputs(row) == files and all(report[k] == ref[k] for k in
                        ("config", "pins", "constraints", "data_sha256", "circuit_sha256")),
                        "non-seed change")
                record.update(variant=variant, sites=[site["name"] for site in sites])
                deliveries.append((record, report, layout, design, sites, row / "chip"))
            except Exception:
                save_report(row / "failure.log", traceback.format_exc())
                failed.append(str(row.relative_to(out)))

    sys.path.insert(0, str(Path(os.environ["XUMI_GM_ROOT"]) / "gatemate"))
    import chip

    tables = {name: chip.get_timings(name) for name in CORNERS}
    for name, table in tables.items():
        cells.verify(table, name)
    edges, ioes = links.switches(data, device, [d[2] for d in deliveries], tables["worst_spd"])
    checks, records = [], []
    for delivery in deliveries:
        record = delivery[0]
        try:
            gap = feedback.inspect(record, delivery[1], delivery[-1], ioes)
            missing_outputs = set()
            if gap:
                record["feedback"] = gap
                missing_outputs = {p["to"] for p in gap["paths"] if p["class"] == "output"}
            gm_systems.measure(*delivery, edges, ioes, tables, feedback=gap)
            records.append(record)
            for name in CORNERS:
                checks.append(sta.compare(out, record, name, True, missing_outputs=missing_outputs))
            scores[record["case"], record["variant"]][record["seed"]] = score(record, delivery[3])
        except Exception:
            row = delivery[-1].parent
            save_report(row / "failure.log", traceback.format_exc())
            failed.append(str(row.relative_to(out)))

    metadata = dict(revision=revision, signoff="not_verified", board="not_run")
    save(out / "coverage.json", dict(**metadata, runs=records))
    version = subprocess.check_output(["sta", "-version"], text=True).strip()
    save(out / "sta.json", dict(**metadata, version=version, runs=checks))
    incomplete = [f"{top}-2/{seed}/{variant}" for (top, variant), rows in scores.items()
                  for seed, sample in rows.items() if sample["status"] == "incomplete"]
    summary = dict(**metadata, baseline=BASE, extra=EXTRA, failed=failed, incomplete=incomplete,
                   planned=len(GROUPS) * len(BASE + EXTRA), groups={})
    for (top, variant), rows in scores.items():
        summary["groups"][f"{top}/{variant}"] = (comparison(rows) if not failed else
                                                dict(samples=list(rows.values())))
    save(out / "summary.json", summary)
    require(not failed, failed)
    print("Additional register path gaps, excluded from selection:", incomplete)
    for key, group in summary["groups"].items():
        print(key, "reduction (ps)", group["reduction_ps"], "allows zero", group["allows_zero"])


if __name__ == "__main__":
    main()
