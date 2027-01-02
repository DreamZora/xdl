"""Perturb the named arc only. These deliberate opens are never hardware inputs."""
import json
from pathlib import Path

from frames import check


def skip(plan, lines):
    for line in lines:
        row = "\t\t\t"+line+";\n"
        check(plan.count(row) == 1, "missing unique edge")
        plan = plan.replace(row, "")
    return plan


def clock():
    for tile, pair in (("x19y30","12"), ("x3y2","03")):
        for rail in (0, 3):
            tag = f"{tile}-{pair}-{rail}"
            m = pair[0]
            arcs = [f"{tile}.gclk{rail},{tile}.clk0", f"{tile}.clk0,{tile}.clk_s{m}",
                    f"{tile}.clk_s{m},{tile}.slice[{m}].clk"]
            controls = {"ingress":arcs[:1], "leaf":arcs[1:2], "endpoint":arcs[2:],
                        "all":arcs, "restore":[]}
            yield tag, tile, rail, controls


def main():
    root = Path("/out/ingress")
    root.mkdir()
    jobs = 0
    for tag, _, _, controls in clock():
        source = Path("/original",tag+".pnl").read_text()
        text = source[source.index("Pnl Version:"):]
        for edit, lines in controls.items():
            job = tag+"_"+edit
            dest = root/job
            dest.mkdir()
            with (dest/(job+".pnl")).open("x") as f:
                f.write(skip(text, lines))
            with (dest/(job+".adc")).open("xb") as f:
                f.write(Path("/original",tag+".adc").read_bytes())
            jobs += 1
    print(json.dumps(dict(ingress=jobs)))


if __name__ == "__main__":
    main()
