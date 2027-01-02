"""Projection only: contact the three roots and the three terminal branches."""
import json
from pathlib import Path
import re

from frames import check
from mesh import switch

INPUTS = dict(d_src="x39y20_e1beg3",ce_src="x39y20_e2beg6",rst_src="x39y20_e2beg2",
              clock_pad="x14y0_inck_2",key_pad="x40y13_q0",rx_pad="x40y35_q1")
OUTPUTS = dict(tx_data="x40y20_a1",tx_enable="x40y20_ce1",tx_reset="x40y20_sr1",
               clock_root="x14y0_inck_2",key_root="x40y13_q0",rx_root="x40y35_q1")
CASES = dict(base=(), ce=("x40y20_local5",), sr=("x40y20_local6",),
             both=("x40y20_local5","x40y20_local6"), cut=())


def package(selected):
    pins = INPUTS | OUTPUTS
    sites, links = [], []
    active = set()
    for label,wire in pins.items():
        x,y = re.match(r"x(\d+)y(\d+)_",wire).groups()
        mode = "entry" if label in INPUTS else "exit"
        fields = []
        if wire in selected["pads"] and wire not in active:
            active.add(wire)
            fields = [f"{{bit={p},value={json.dumps(bool(v))}}}" for p,v in selected["pads"][wire]]
        sites.append(f'{{name="{label}",pad="{label}",mode="{mode}",x={x},y={y},resources=["{label}"],'
                     f'pins={{p="{wire}"}},writes=[{",".join(fields)}]}}')
    check(active==selected["pads"].keys(),"unused contacts")
    blocked = {name:[] for name in CASES}
    for dst,row in selected["links"].items():
        links.append(switch(row["alias"],row["src"],dst,row["writes"]))
        if "parallel" in row:
            other, = row["parallel"].keys()-{row["alias"]}
            pairs = zip(row["positions"],row["parallel"][other],strict=True)
            links.append(switch(other,row["src"],dst,pairs))
            for name,mirrors in CASES.items():
                blocked[name].append(row["alias"] if dst in mirrors else other)
            if dst=="x40y20_local5":
                blocked["cut"].append(row["alias"])
    check(len(links)==7 and len(blocked["cut"])==3,"parallel switches")
    wires = sorted(set(pins.values())|selected["links"].keys())
    recipe = Path("/window.toml").read_text().split("[recipe]\n")[1].split("[modes.read]")[0]
    with Path("/out/device.toml").open("x") as out:
        print(f"""schema=2
part="serial_pads"
package="boundary"
revision="paired-1"
requires=["routing","frames"]
bits=4915136
resources={json.dumps(list(pins))}
wires={json.dumps(wires)}
sites=[{",".join(sites)}]
switches=[{",".join(links)}]
[modes]
entry={{role="input",output="p"}}
exit={{role="output",input="p"}}
[recipe]
{recipe}""",file=out)
    for name,disabled in blocked.items():
        with Path("/out",name+".json").open("x") as out:
            json.dump(dict(part="serial_pads",package="boundary",pins={k:k for k in pins},
                           disabled_switches=disabled),out)
    print(json.dumps(dict(contacts=len(active),ports=len(pins),switches=len(links))))


if __name__=="__main__":
    package(json.loads(Path("/selected.json").read_bytes()))
