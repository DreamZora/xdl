"""Separate the TD calibration, Xumi production and after-the-fact readback."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ...evidence_output import save_report
from ...stage133bind.sandbox import libs
from ..tdpins.compare import run
from ..tddata.__main__ import LABELS as LUT_LABELS
from .fixtures import CHECKS, tables

KIT = "82d32371ccb1cbf5413bc7e1ceba75e3b120ebdd256c134e185419b5020ebbd4"
HERE = Path(__file__).resolve().parent


def produce(kit, dest):
    exe = kit/"xumi"
    prefix = ["--ro-bind", exe, "/xumi", *libs([exe]), "--ro-bind", dest/"model", "/data",
              "--ro-bind", HERE/"pins.json", "/pins.json"]
    source = (HERE/"sample.xum").read_text()
    for name in ("first", *CHECKS, "unqualified"):
        work = dest/"native"/name
        work.mkdir(parents=True)
        cols = tables(name if name != "unqualified" else "first")
        values = [sum(((word >> r) & 1) << b for b, word in enumerate(cols)) for r in range(16)]
        save_report(work/"data.hex", "".join(f"{v:x}\n" for v in values))
        design = source.replace("rd, fetch", "rd, 1") if name == "unqualified" else source
        save_report(work/"sample.xum", design)
        proc = run([*prefix, "--bind", work, "/work", "--chdir", "/work", "/xumi", "implement",
                    "sample.xum", "--image", "DATA=data.hex", "--pins", "/pins.json",
                    "--device-data", "/data", "--seed", "1", "--out", "delivery"], work/"error.log")
        if name == "unqualified":
            if proc.returncode != 1 or "cannot exclude same-word collision" not in proc.stderr or (work/"delivery").exists():
                raise ValueError("collision not rejected")
        elif proc.returncode or json.loads(proc.stdout)["implementation"] != "native":
            raise ValueError("delivery failed "+name)
        print("native",name,"exit",proc.returncode,flush=True)


def main():
    cli = ArgumentParser(description=__doc__)
    for key in ("out","first","labels","package","training","planes","fields","kit"):
        cli.add_argument("--"+key, type=Path, required=True)
    for key in ("checks","free","placement","controls","second","unseen","report"):
        cli.add_argument("--"+key, type=Path)
    args = cli.parse_args()
    if (args.kit/"revision.txt").read_text().strip() != KIT:
        cli.error("use the pinned Actions program")
    os.umask(0o077)
    dest = args.out.resolve()
    top = HERE.parent
    reader = ["--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
              "--ro-bind", args.fields.resolve(strict=True), "/fields.json",
              "--ro-bind", (args.first/"first").resolve(strict=True), "/first",
              "--ro-bind", args.labels.resolve(strict=True), "/labels",
              "--ro-bind", args.package.resolve()/"td.log", "/package/td.log",
              "--ro-bind", args.training.resolve(), "/training", "--chdir", "/tmp"]
    for key, src in dict(frames="td/frames", check="tddata/check", predict="tddata/predict",
                         projection="tddata/compare", readback="tdtruth/readback", sites="tddata/sites",
                         reader="tddram/reader", fixtures="tddram/fixtures").items():
        reader.extend(["--ro-bind",top/(src+".py"),"/"+key+".py"])
    for name in ("first", *LUT_LABELS):
        reader.extend(["--ro-bind",args.planes.resolve()/name,"/planes/"+name])
    command = ["/usr/bin/python3","-SB","/reader.py"]
    if not args.checks:
        dest.mkdir()
        (dest/"model").mkdir()
        save_report(dest/"tables.json", json.dumps(LUT_LABELS)+"\n")
        reader.extend(["--ro-bind", dest/"tables.json", "/tables.json"])
        proc = run([*reader,"--ro-bind", HERE/"sample.toml", "/sample.toml",
                    "--bind",dest/"model","/model",*command,"train"],dest/"train.log")
        if proc.returncode:
            return proc.returncode
        save_report(dest/"training.json",proc.stdout)
        produce(args.kit.resolve(), dest)
        from .pair import produce as paired
        paired(args.kit.resolve(), dest)
    else:
        if not args.report:
            cli.error("--report needs a fresh output directory")
        args.report.mkdir()
        reader.extend(["--ro-bind", dest/"tables.json", "/tables.json"])
        for key in ("native","pair"):
            reader.extend(["--ro-bind", dest/key, "/"+key])
        for key in ("checks","free","placement","controls","second","unseen"):
            reader.extend(["--ro-bind",getattr(args,key).resolve(strict=True),"/"+key])
        proc = run([*reader,*command,"verify"],args.report/"verify.log")
        if proc.returncode:
            return proc.returncode
        save_report(args.report/"report.json",proc.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
