"""Emit an electrode list without a single net, selector, payload, or target placement."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
import re


def main():
    from ....evidence_output import save_report
    from ...td.reports import require
    from ...tdclock.mesh import inspector
    from ...tdpins.compare import run
    from ...tdcarry.joint import mount
    from .reflected import SAMPLES

    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--archive",type=Path,required=True)
    cli.add_argument("--out",type=Path,required=True)
    args = cli.parse_args()
    os.umask(0o077)
    args.out = args.out.resolve()
    args.out.mkdir()
    (args.out/"data").mkdir()
    cmd = inspector()
    mount(cmd,Path(__file__),"ports.py")
    for i,(group,case) in enumerate(SAMPLES):
        source = args.archive/"tddata"/group/"yadan_monitor"/case
        mount(cmd,source/"td/design.pnl",f"{i}.pnl")
        mount(cmd,source/"sample.json",f"{i}.json")
    proc = run([*cmd,"--bind",args.out/"data","/out","/usr/bin/python3","-SB","/ports.py"],
               args.out/"worker.log")
    save_report(args.out/"report.json",proc.stdout)
    require(proc.returncode==0,"independent port map")


def inspect():
    from frames import check
    from trees import edges
    previous = None
    for i in range(3):
        text = Path(f"/{i}.pnl").read_text()
        data = json.loads(Path(f"/{i}.json").read_bytes())
        check(data["case"]["seed"] in (1,6,18) and data["case"]["strategy"]=="timing"
              and data["steps"][0]["exit_code"]==0,"independent sample")
        pins = {r["name"]:(r["pin"],r["direction"]) for r in data["io"]}
        result = {}
        for direction,name,tile,lane in re.findall(
                r"\b(input|output) (\w+) (x\d+y\d+)_(\d+) \w+;",text):
            pin,role = pins[name]
            check(role==direction.upper(),"direction")
            pad = f"{tile}.pad[{lane}]."
            if name=="clk":
                wire, = [a for a,b in edges(text) if a==f"{tile}.inck_{lane}"]
                result[pin] = {"clock":wire.replace(".","_",1)}
            elif role=="INPUT":
                wire, = [b for a,b in edges(text) if a==pad+"di"]
                result[pin] = {"input":wire.replace(".","_",1)}
            else:
                terms = [(b.removeprefix(pad),a.replace(".","_",1)) for a,b in edges(text) if b.startswith(pad)]
                check(len(terms)==4 and {v for v,_ in terms}=={"do[0]","ce","osclk","rst"},"pad receivers")
                result[pin] = dict(terms)
        check(set(result)=={"P34","P50","P52","P54"} and
              (previous is None or previous==result),"port binding")
        previous = result
    with Path("/out/ports.json").open("x") as f:
        json.dump(result,f,indent=2)
    print(json.dumps(dict(samples=3,pads=4,contacts=7,target_mounted=False),indent=2))


if __name__=="__main__":
    main() if __package__ else inspect()
