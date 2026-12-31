"""Run the reviewed P1 probes. Full original tool files stay in a fresh output directory."""
import argparse
import csv
import json
from pathlib import Path
from tempfile import mkdtemp

from ...stage7d.measure import digest
from ...stage10 import CHECKS, FORMATS, ROOT
from . import HERE, TARGET, SCOPES
from .audit import LO, HI, compare, readback
from .engine import FAULTS, generate

SCENES = ("base", *SCOPES, *FAULTS)
REFERENCE = ROOT / "experiments/stage10/evidence"


def check_baseline(fmt, corner, baseline):
    with (REFERENCE / fmt / "slack_ns.tsv").open() as src:
        original = {(row["launch"], row["capture"], row["mode"]): row[corner + "-base"]
                    for row in csv.DictReader(src, delimiter="\t")}
    if original != {k: str(v.slack) for k, v in baseline.items()}:
        raise ValueError(f"E_BASE changed Stage 10 {fmt}/{corner} coverage or slack")


def serialize(path, obj):
    path.write_text(json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False)+"\n")


def fields(value):
    if value is None:
        return ["missing"] * 8
    return [*(value.edges or ["-", "-"]), value.margin, value.budget or "-", value.library,
            value.arrival, value.required, value.slack]


def summarize(root, index):
    report = dict(stage="L2", clock="ideal rising clk 10 ns", parasitics="none extracted",
                  inputs=index["inputs"]["sha256"], tools=index["tools"], liberty=index["liberty"],
                  review=index["review"], modes=index["modes"], formats={},
                  pair=list(TARGET), checked=0, observed=0, analyses=0, scenes={})
    columns = ("launch", "capture", "uncertainty", "bound", "library", "arrival", "required", "slack")
    rows = [["format", "corner", "scene", "observed", "violation_count",
             *(f"{kind}_{col}_ns" for kind in ("min", "max") for col in columns), "log_sha256"]]
    for fmt in FORMATS:
        impl = index["formats"][fmt]
        mapped = impl["mapping"]
        aliases = mapped["aliases"]
        record = dict(source=mapped["source"], netlist=mapped["netlist"],
                      launch=aliases[TARGET[0]], capture=aliases[TARGET[1]], modes=impl["modes"],
                      commands=impl["review"], violations={})
        report["formats"][fmt] = record
        if set(impl["runs"]) != index["liberty"].keys() or len(impl["runs"]) != 3:
            raise ValueError("E_COVER missing corner")
        for corner, runs in sorted(impl["runs"].items()):
            if runs.keys() != set(SCENES):
                raise ValueError("E_COVER missing scenario")
            folder = root / "project" / fmt
            violations = {}
            for label in SCENES:
                scene = runs[label]
                path = folder/f"{corner}-{label}.log"
                if digest(path) != scene["log"] or digest(path.with_suffix(".sdc")) != scene["sdc"]:
                    raise ValueError(f"E_STALE {path}")
                table = readback(path.read_text(), scene["token"], aliases)
                if label == "base":
                    base = table
                    check_baseline(fmt, corner, base)
                detail = compare(label, table, base, scene["lines"], aliases)
                negative = detail.pop("violations")
                if negative:
                    violations[label] = negative
                detail["review"] = FAULTS.get(label, label)
                if detail != report["scenes"].setdefault(label, detail):
                    raise ValueError(f"E_EFFECT changed fault classification {fmt}/{corner}/{label}")
                rows.append([fmt, corner, label, len(table), len(negative), *fields(table.get(LO)),
                             *fields(table.get(HI)), scene["log"]])
                report["checked"] += len(CHECKS)
                report["observed"] += len(table)
                report["analyses"] += 1
                if corner.startswith("typ_"):
                    record.setdefault("readback", {})[label] = scene["lines"]
            record["violations"][corner] = violations
        record["budget_violations"] = sorted(corner for corner, cases in record["violations"].items()
                                             if HI in cases.get("budget", []))
        if not record["budget_violations"]:
            raise ValueError(f"E_EFFECT no real max-delay violation in {fmt}")
    with (root/"paths.tsv").open("w") as handle:
        csv.writer(handle, delimiter="\t", lineterminator="\n").writerows(rows)
    report["paths"] = digest(root/"paths.tsv")
    excerpts(root, index)
    report["examples"] = digest(root/"examples.txt")
    serialize(root/"results.json", report)
    return report


def excerpts(root, index):
    """Raw, unedited target pair blocks for offline auditing."""
    impl = index["formats"]["v"]
    aliases = impl["mapping"]["aliases"]
    first, last = aliases[TARGET[0]]["launch"], aliases[TARGET[1]]["capture"]
    corner, = [name for name in impl["runs"] if name.startswith("typ_")]
    lines = []
    for label in ("base", "uncertainty", "budget", "masked_budget", "static", "multi", "no_hold"):
        log = (root/"project/v"/f"{corner}-{label}.log").read_text()
        lines.append("SCENE " + label)
        for mode in ("min", "max"):
            key = f"CHECK {first} {last} {mode}\n"
            block = log.split(key, 1)[1].split("\nCHECK ", 1)[0]
            lines.append(key + block.rstrip())
    (root/"examples.txt").write_text("\n".join(lines) + "\n")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=ROOT/"target/release/xumi")
    cli.add_argument("--libs", type=Path, required=True, help="pinned SG13G2 fast, typical and slow libraries")
    cli.add_argument("--out", type=Path, default=ROOT/"target/constraints-exceptions")
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    args.out.mkdir(exist_ok=True, parents=True)
    root = Path(mkdtemp(prefix="run-", dir=args.out.resolve()))
    print("Raw OpenSTA files", root, flush=True)
    try:
        index = generate(root, args.compiler.resolve(strict=True), args.libs.resolve(strict=True))
        report = summarize(root, index)
        if args.compare:
            archive = json.loads((HERE/"results.json").read_bytes())
            observed = json.loads((root/"results.json").read_bytes())
            for obj in (archive, observed):
                del obj["tools"]["compiler"]
            if (archive != observed or digest(HERE/"paths.tsv") != observed["paths"]
                    or digest(HERE/"examples.txt") != observed["examples"]):
                raise ValueError("E_STALE result differs from archived evidence")
    except (ValueError, OSError, RuntimeError) as exc:
        cli.error(str(exc))
    print(f"{report['analyses']} STA runs, {report['observed']} paths in {report['checked']} probes, "
          f"{len(FAULTS)} injected errors detected per implementation and corner")
    for fmt, impl in report["formats"].items():
        print(fmt, "0.55 ns max delay VIOLATED in", ", ".join(impl["budget_violations"]))


if __name__ == "__main__":
    main()
