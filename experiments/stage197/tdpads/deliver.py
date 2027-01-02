"""Use the exact tested Xumi in separate namespaces for compilation and each route choice."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ...evidence_output import save_report
from ...stage133bind.sandbox import libs
from ..td.reports import require
from ..tdcarry.change import REVISION
from ..tdcarry.native import HERE
from ..tdpins.compare import run

LABELS = ("base", "d", "ce", "rst", "clk", "data", "mixed", "all", "zero", "together")
FAULTS = ("cut_d", "cut_ce", "cut_rst", "cut_clk", "conflict")


def main():
    parser = ArgumentParser(description=__doc__)
    for option in ("kit", "out", "prepared"):
        parser.add_argument("--"+option, type=Path, required=True)
    args = parser.parse_args()
    require((args.kit/"revision.txt").read_text().strip() == REVISION, "Actions revision")
    os.umask(0o077)
    out = args.out.resolve()
    out.mkdir()
    save_report(out/"revision.txt", REVISION+"\n")
    part = (args.prepared/"data").resolve(strict=True)
    exe = (args.kit/"xumi").resolve(strict=True)
    tool = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/work"]
    packed = run(["--bind",out,"/work",*tool,"--ro-bind",part/"device.toml","/part/device.toml",
                  "/xumi","device","compile","/part","--out","pack"],out/"compile.log")
    require(packed.returncode == 0, "compile pads")
    results = {}
    for case in (*LABELS, *FAULTS, "restore"):
        folder = out/case
        folder.mkdir()
        file = (part/"conflict.toml","/part/device.toml") if case=="conflict" else (out/"pack","/part")
        pins = part/("base.json" if case=="conflict" else case+".json")
        attempt = run(["--bind", folder, "/work", *tool, "--ro-bind", *file, "--ro-bind", pins, "/pins",
                       "--ro-bind", HERE/"divider.xum", "/divider.xum",
                       "/xumi","implement","/divider.xum","--device-data","/part","--pins","/pins",
                       "-P","INIT=0","-P","KEY=3","--seed","1","--out","delivery"], folder/"implement.log")
        if attempt.returncode == 1:
            require("E_IMPLEMENT" in attempt.stderr and not (folder/"delivery").exists(), "diagnostics")
            results[case] = "E_IMPLEMENT"
        else:
            require(attempt.returncode == 0 and json.loads(attempt.stdout)["implementation"]=="native", "native")
            results[case] = "delivered"
        print(case,results[case],flush=True)
    save_report(out/"status.json",json.dumps(results,indent=2)+"\n")
    require(all((name in FAULTS) == (result=="E_IMPLEMENT") for name,result in results.items()),
            "route status")


if __name__ == "__main__":
    main()
