"""Private replay: bind only the branch inventory, frozen selectors and delivered files."""
from argparse import ArgumentParser
from pathlib import Path
import os

from .....evidence_output import save_report
from ....td.reports import require
from ....tdcarry.joint import mount
from ....tdclock.mesh import inspector
from ....tdpins.compare import run
from ..__main__ import TARGET, REVISION


def main():
    cli = ArgumentParser(description=__doc__)
    for name in ("archive", "inventory", "model", "native", "out"):
        cli.add_argument("--"+name, type=Path, required=True)
    args = cli.parse_args()
    require((args.native/"revision.txt").read_text().strip()==REVISION, "Actions build")
    os.umask(0o077)
    args.out = args.out.resolve()
    args.out.mkdir()
    cmd = inspector()
    here = Path(__file__).resolve().parent
    mount(cmd, here.parents[2]/"tdclock/fanout_check.py", "fanout.py")
    mount(cmd, here/"verify.py", "verify.py")
    mount(cmd, args.inventory/"data/ledger.json", "ledger.json")
    mount(cmd, args.model/"data/links.json", "links.json")
    for case in ("base","restore"):
        mount(cmd, args.native/case/"delivery", "delivery/"+case)
    mount(cmd, args.archive/"tddata/special-28e455b1"/TARGET/"td/design.bit", "target.bit")
    result = run([*cmd,"/usr/bin/python3","-SB","/verify.py"],args.out/"worker.log")
    save_report(args.out/"report.json",result.stdout)
    require(result.returncode==0, "serial control replay")


if __name__=="__main__":
    main()
