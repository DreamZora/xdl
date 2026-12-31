"""Verify 104 external delay requirements on both Stage 10 mappings."""
import argparse
import json
from pathlib import Path
import shutil
from tempfile import mkdtemp

from ...stage10 import FORMATS, ROOT
from .analyze import check, skew
from .execute import HERE, execute
from .ports import PORTS, SCENES, endpoints, expected


def matrix(items):
    entries = ["port\tref\tdata\tbound\t" + "\t".join(SCENES)]
    for key in expected():
        values = [" ".join(map(str, items[s][key])) if key in items[s] else "-" for s in SCENES]
        entries.append("\t".join([*key, *values]))
    return "\n".join(entries) + "\n"


def verify(root, report):
    folder = root/"evidence"
    folder.mkdir()
    for fmt in FORMATS:
        unit = report[fmt]
        source = root/"project"/fmt
        pins = endpoints(unit["mapping"])
        tables, summaries = {}, {}
        for scene in SCENES:
            stamps = unit["artifacts"][scene]
            summaries[scene], tables[scene] = check(source, scene, stamps, pins)
        summed = [port for port in PORTS if port.startswith("sum")]
        unit.update(scenarios=summaries, external_skew=skew(tables["both"], summed))
        print(fmt, "observed / matched", [(k, s["observed"], s["matched"]) for k, s in summaries.items()])
        print(fmt, "largest output interval (fs)", unit["external_skew"]["interval_fs"])
        (folder/(fmt+".tsv")).write_text(matrix(tables))
    if (folder/"v.tsv").read_bytes() != (folder/"rtlil.tsv").read_bytes():
        raise ValueError("independent mappings differ on I/O timing")
    for name in ("both.sdc", "both.log", "both.effective", "overwrite.effective"):
        shutil.copyfile(root/"project"/"v"/name, folder/name)
    (folder/"report.json").write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")
    return folder


def compare(folder):
    stored = HERE/"evidence"
    for name in ("v.tsv", "rtlil.tsv", "both.sdc", "both.log", "both.effective", "overwrite.effective"):
        if (folder/name).read_bytes() != (stored/name).read_bytes():
            raise ValueError(f"changed evidence {name}")
    reports = [json.loads((p/"report.json").read_text()) for p in (folder, stored)]
    for report in reports:
        del report["tools"]["xumi"]
    if reports[0] != reports[1]:
        raise ValueError("changed timing inputs, coverage or achieved delays")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=ROOT/"target/release/xumi")
    cli.add_argument("--libs", type=Path, required=True)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    parent = ROOT/"target/constraints/ddr"
    parent.mkdir(parents=True, exist_ok=True)
    root = Path(mkdtemp(prefix="run-", dir=parent))
    print(root)
    evidence = verify(root, execute(root, args.compiler.resolve(strict=True), args.libs.resolve(strict=True)))
    if args.compare:
        compare(evidence)


if __name__ == "__main__":
    main()
