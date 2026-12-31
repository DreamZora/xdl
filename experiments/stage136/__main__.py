"""Rebuild both revisions; check the original, faulty and restored designs."""
import argparse
import json
import os
from pathlib import Path
from time import perf_counter

from ..stage94.check import run, simulate
from . import device, faults
from .bench import LANGS, ROOT, bench
from .oracle import trace


def interpreter(work, source, rows):
    path = work / "events.jsonl"
    with path.open("w") as stream:
        for p, pre, post in rows:
            for inputs, expected in ((dict(p, clk_src=0, clk_dst=0), pre), (p, post)):
                print(json.dumps(dict(inputs=inputs, expect=expected)), file=stream)
    record = run(work, os.environ["XUMI136"], source / "Trial.xum", "--events", path)
    summary = json.loads(record.splitlines()[-1])
    if summary != dict(engine="interpreter", events=len(rows)*2, checked=len(rows)*2, status="ok"):
        raise ValueError(summary)
    return summary


def exercise(work, lang, version):
    upgrade = version != "before"
    source = ROOT / lang / version
    public, _ = trace(upgrade, False)
    hidden, _ = trace(upgrade, True)
    rows = public + hidden
    result = {}
    if upgrade:
        for tag, edit in (("missing", faults.MISSING), ("omit", faults.OMIT)):
            result[tag] = faults.diagnostic(work / tag, lang, source, edit, hidden)
    # Generate from the untouched source after probing the broken copies.
    bench(work, upgrade, rows)
    start = perf_counter()
    run(".", "sh", ROOT / "build.sh", lang, source, work)
    generated = perf_counter()
    run(work, "iverilog", "-g2012", "-s", "Trial", "-tnull", "Trial.sv")
    simulate(work, "Trial.sv", "Trial", len(rows))
    result["cold_ms"] = dict(sv=round(1000*(generated-start), 3),
                             checked=round(1000*(perf_counter()-start), 3))
    if lang == "xumi":
        result["native"] = interpreter(work, source, rows)
    result["synthesis"] = device.synthesis(work, upgrade, len(rows))
    result["device"] = device.device(work, upgrade, len(rows))
    if upgrade:
        pins = work / "pins"
        pins.mkdir()
        bench(pins, True, hidden)
        simulate(pins, "../Trial.sv", "Trial", len(hidden))
        result["pin_faults"] = faults.pins(pins, hidden)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--language", choices=LANGS, action="append")
    args = parser.parse_args()
    output = args.out.resolve()
    output.mkdir(parents=True)
    os.environ["XUMI136"] = str(args.compiler.resolve(strict=True))
    report = dict(public=trace(True, False)[1], hidden=trace(True, True)[1])
    for lang in args.language or LANGS:
        report[lang] = {}
        for version in ("before", "after"):
            work = output / lang / version
            work.mkdir(parents=True)
            value = exercise(work, lang, version)
            report[lang][version] = value
            (work / "result.json").write_text(json.dumps(value, indent=2) + "\n")
            print(lang, version, value["synthesis"], value["device"]["placed"], flush=True)
    (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
