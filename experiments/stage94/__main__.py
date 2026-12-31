"""Run the cross-language suite on 728c782b or one explicit candidate executable."""

import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from . import cpu, crossings, hx8k
from .check import check, run
from .faults import faults
from .spec import BUS, IDS
from .xumi import native

LANGS = ("xumi", "chisel", "spinal", "veryl")
BASE = Path("target/stage94/xumi/target/release/xdl")
HERE = Path("experiments/stage94")


def write(path, report):
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")


def suite(out, compiler):
    out.mkdir(parents=True)
    os.environ["XUMI94"] = str(compiler.resolve(strict=True))
    core = cpu.build(compiler, out)
    summary = {}
    for lang in LANGS:
        print(lang, "generating", flush=True)
        designs = out / lang
        log = run(Path.cwd(), "sh", HERE / lang / "build.sh", designs)
        (designs / "build.log").write_text(log)
        report = {}
        for key in IDS:
            print(lang, key, flush=True)
            with TemporaryDirectory(dir=designs) as tmp:
                work = Path(tmp).resolve()
                source = designs / (key + ".sv")
                value = check(work, source, key, synth=True)
                report[key] = value
                if key == "cdc":
                    value["synchronizers"] = crossings.inspect(work)
                if key in BUS:
                    value["firmware"] = cpu.run(source, key, core, work)
                    if cpu.run(work / "net.v", key, core, work) != value["firmware"]:
                        raise ValueError(f"{lang}/{key}: synthesized CPU trace mismatch")
                value["device"] = hx8k.device(work, key, value["steps"])
                if lang == "xumi":
                    value["native"] = native.check(key)
                    value["additional"] = {}
                    for suffix in (".v", ".il", ".gates.il"):
                        value["additional"][suffix] = check(work, designs / (key + suffix), key, synth=True)
                if lang == "veryl":
                    from .veryl.native import replay
                    value["native"] = {"steps": replay(designs, key)}
            write(designs / "report.json", report)
        with TemporaryDirectory(dir=designs) as tmp:
            report["faults"] = faults(Path(tmp), designs)
        write(designs / "report.json", report)
        summary[lang] = report
    write(out / "report.json", summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path, help="new working directory")
    parser.add_argument("--compiler", type=Path, default=BASE)
    args = parser.parse_args()
    suite(args.out, args.compiler)
