"""Exercise each local equation on dedicated pins in one independent Xumi window."""
import json
from pathlib import Path
import re
import tomllib

from frames import check


def toml(value):
    if isinstance(value, dict):
        return "{"+",".join(k+"="+toml(v) for k,v in value.items())+"}"
    if isinstance(value, list):
        return "["+",".join(map(toml,value))+"]"
    return json.dumps(value)


def shannon(names, truth):
    check(len(truth)==1<<len(names),"table size")
    if len(set(truth))==1:
        return truth[0]
    if truth in ("01","10"):
        return ("" if truth=="01" else "!")+names[0]
    half = len(truth)//2
    zero = shannon(names[:-1],truth[:half])
    one = shannon(names[:-1],truth[half:])
    if zero == one:
        return zero
    if zero == "0":
        return f"({names[-1]} & {one})"
    if one == "0":
        return f"(!{names[-1]} & {zero})"
    if zero == "1":
        return f"(!{names[-1]} | {one})"
    if one == "1":
        return f"({names[-1]} | {zero})"
    return f"({names[-1]} ? {one} : {zero})"


def emit():
    functions = json.loads(Path("/functions.json").read_bytes())["functions"]
    rows = json.loads(Path("/ledger.json").read_bytes())["rows"]
    roots = {r["id"]:r["root"] for r in rows}
    recipe = tomllib.loads(Path("/window.toml").read_text())
    graph = dict(schema=2,part="observed_logic",package="internal_pins",revision="serial_logic_1",
                 requires=["fixed","frames"],bits=recipe["bits"],recipe=recipe["recipe"],
                 modes=dict(source=dict(role="input",output="p"),sink=dict(role="output",input="p")),
                 resources=[],wires=[],sites=[])
    ports = []
    outputs = []
    first = 0
    count = 0
    binds = {}
    for index, (site, record) in enumerate(functions.items()):
        x, y = map(int,re.match(r"x(\d+)y(\d+)",site).groups())
        truth = record["truth"]
        width = len(record["inputs"])
        if record["kind"] == "M_FX":
            a,b = [roots[p] for p in record["inputs"][:4]], [roots[p] for p in record["inputs"][4:8]]
            check(a == b and len(set(a))==4 and len(truth)==512, "FX grouping")
            truth = "".join(truth[i+16*i+256*s] for s in (0,1) for i in range(16))
            width = 5
        count += len(truth)
        names = [f"p{j}" for j in range(width)]
        wires = [f"i{j:03}" for j in range(first,first+width)]
        first += width
        result = f"o{index:03}"
        for wire in wires+[result]:
            role = "sink" if wire==result else "source"
            ports.append(("out " if role=="sink" else "in ")+wire+": bit")
            graph["wires"].append(wire)
            graph["resources"].append(wire)
            graph["sites"].append(dict(name=wire,pad=wire,mode=role,pins={"p":wire},resources=[wire],x=x,y=y))
            binds[wire] = wire
        graph["modes"][site] = dict(role="fixed",inputs=names,output="q",truth=truth)
        graph["resources"].append(site)
        pins = dict(zip(names,wires,strict=True),q=result)
        graph["sites"].append(dict(name=site,mode=site,x=x,y=y,pins=pins,resources=[site],
                                   writes=[dict(bit=p,value=bool(v)) for p,v in record["writes"]]))
        outputs.append("    drive "+result+" = "+shannon(wires, truth))
    check(first==299 and len(outputs)==88,"terminal counts")
    with Path("/out/logic.xum").open("x") as f:
        print("module serial_logic(\n    "+",\n    ".join(ports)+"\n) {",file=f)
        print("\n".join(outputs)+"\n}",file=f)
    with Path("/out/pins.json").open("x") as f:
        json.dump(dict(part=graph["part"],package=graph["package"],pins=binds),f)
    for kind in ("device","conflict"):
        if kind=="conflict":
            row = graph["sites"][-1]["writes"][0]
            graph["sites"][0]["writes"] = [dict(bit=row["bit"],value=not row["value"])]
        with Path("/out",kind+".toml").open("x") as stream:
            for k, v in graph.items():
                print(k+"="+toml(v),file=stream)
    print(json.dumps(dict(inputs=first,outputs=len(outputs),address_rows=count)))


if __name__ == "__main__":
    emit()
