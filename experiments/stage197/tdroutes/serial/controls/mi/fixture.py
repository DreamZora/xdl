"""One physical input with a deliberate RTL tie, a crossed tie or a signal."""
from argparse import ArgumentParser
from pathlib import Path
import os

from .....td.reports import require
from .....tdclock.__main__ import build
from .....tdclock.fixtures import source, fixture

SITES = ("x1y56z1","x3y54z1","x38y4z1")
PROBES = {"one":"1'b1","zero":"1'b0","signal":"a","restore":"1'b1"}


def main():
    cli = ArgumentParser(description=__doc__)
    for key in ("td-root","license-dir","out"):
        cli.add_argument("--"+key,type=Path,required=True)
    cli.add_argument("--sites",nargs="+",choices=SITES,default=SITES)
    args = cli.parse_args()
    require(os.sched_getaffinity(0)=={4}, "pin this comparison to CPU 4")
    require(not any(args.out.resolve().is_relative_to(d.resolve()) for d in
                    (args.license_dir, args.td_root)), "separate output required")
    os.umask(0o077)
    args.out.mkdir()
    args.group = "test"
    original = source(1,2).replace('.CEMUX("CE")','.CEMUX("1")')
    require(original.count(".mi({b,a})")==1,"explicit MI port")
    for site in args.sites:
        for name, value in PROBES.items():
            text = original.replace(".mi({b,a})",".mi({b,"+value+"})")
            require(build(args,args.out/site/name,text,fixture(site),False)==0,"serial MI fixture")


if __name__=="__main__":
    main()
