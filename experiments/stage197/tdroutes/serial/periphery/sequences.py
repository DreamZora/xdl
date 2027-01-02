"""Independent PNL controls. Neither the target timing-23 PNL nor its image is used."""
from pathlib import Path

CORE = "x16y18.hpspx3"
RIGHT = "x16y18.hspx3r"
LEFT = "x16y18.hspx3l"
ARCS = {"in": "x16y36.vtk25,"+CORE, "right": CORE+","+RIGHT, "left": CORE+","+LEFT}


def cuts(label):
    yield "base", ()
    yield "feed", ("in",)
    yield "right", ("right",)
    yield "pair", ("in", "right")
    if label == "hand":
        yield "left", ("left",)
        yield "pair_l", ("in", "left")
        yield "both", ("left", "right")
        yield "all", ("in", "left", "right")
    if label == "other":
        for key in ("done", "init", "joint"):
            yield key, ()
        for key in ("pullup", "none", "keeper", "pulldown"):
            yield key, ()
    yield "restore", ()


def alter(text, case, endpoints):
    for key in endpoints:
        marker = "\t\t\t"+ARCS[key]+";\n"
        if text.count(marker) != 1:
            raise ValueError("expected one "+key+" connection")
        text = text.replace(marker, "")
    for key in ("done", "init"):
        if case in (key, "joint"):
            marker = key.upper()+"_PERSISTN:"
            if text.count(marker+"ENABLE\n") != 1:
                raise ValueError("unexpected persistence option")
            text = text.replace(marker+"ENABLE\n", marker+"DISABLE\n")
    return text


def create():
    text = Path("/original.pnl").read_text()
    adc = Path("/original.adc").read_bytes()
    label = Path("/label").read_text()
    for name, endpoints in cuts(label):
        with Path("/out", name+".pnl").open("x") as dst:
            dst.write(alter(text, name, endpoints))
        with Path("/out", name+".adc").open("xb") as dst:
            dst.write(adc)


if __name__ == "__main__":
    create()
