"""User-plan edits. No vendor data, positions or executable logic in the public device path."""
from pathlib import Path
import re

from frames import check

BASIC = dict(MODE="LOGIC", DEMUX0="D", DEMUX1="D", CMIMUX0="C", CMIMUX1="C",
             LSFMUX0="LUTF", LSFMUX1="LUTF", LSFXMUX0="LUTG", LSFXMUX1="LUTG")
ALT = dict(MODE=["RIPPLE"], DEMUX0=["E"], DEMUX1=["E"], CMIMUX0=["MI"], CMIMUX1=["MI"],
           LSFMUX0=["SUM", "FUNC5"], LSFMUX1=["SUM", "FUNC5"],
           LSFXMUX0=["SUM", "FUNC6"], LSFXMUX1=["SUM", "FUNC7"])
SUM = dict(LSFMUX0="SUM", LSFMUX1="SUM", LSFXMUX0="SUM", LSFXMUX1="SUM")
INPUT = dict(DEMUX0="E", DEMUX1="E")
RIPPLE = dict(MODE="RIPPLE", **SUM, **INPUT)
SINGLES = {key+"_"+value: {key:value} for key, options in ALT.items() for value in options}
COMBINED = dict(both=dict(LSFMUX0="FUNC5", LSFMUX1="FUNC5"),
                outputs=SUM, paired=dict(**INPUT, CMIMUX0="MI", CMIMUX1="MI"), carry=RIPPLE,
                wide=dict(LSFMUX0="FUNC5", LSFMUX1="FUNC5", LSFXMUX0="FUNC6", LSFXMUX1="FUNC7"),
                restore={})
LOGIC = {"base":{}} | SINGLES | COMBINED
REMOTE = {"base":{}} | COMBINED
HAND = {"base":{}}
for z in (2,3):
    for key in RIPPLE:
        HAND[f"z{z}_"+key] = {z:{key:BASIC[key]}}
    HAND[f"z{z}_logic"] = {z:{k:BASIC[k] for k in RIPPLE}}
HAND["restore"] = {}


def body(text):
    return text[text.index("Pnl Version:"):]


def changed(text, tile, z, original, edits):
    end = text.index(f"\n\t\tlocation {tile}_{z};")
    start = text.rindex("\n\tinstance ", 0, end)
    block = text[start:end]
    check("model lslice;" in block, "not LSLICE")
    for key, value in original.items():
        item = f"\n\t\t\t{key}:{value}\n"
        check(block.count(item) == 1, "missing field "+key)
        if key in edits:
            block = block.replace(item, f"\n\t\t\t{key}:{edits[key]}\n")
    return text[:start]+block+text[end:]


def remove_links(text, indices):
    blocks = text.split("\n\tnet ")
    links = [i for i,b in enumerate(blocks) if ", fco," in b and ", fci," in b]
    check(len(links) == 5, "five dedicated links")
    for i in links:
        check(len(re.findall(r"^\s*[^,\s]+, (?:fco|fci), \[\d+,\d+\] ;$", blocks[i], re.M)) == 2
              and not re.search(r"^\s+x[^,\s]+,x[^;\s]+;$", blocks[i], re.M), "dedicated pair")
    return "\n\tnet ".join(b for i,b in enumerate(blocks) if i not in {links[n] for n in indices})


def inputs(result):
    def emit(label, text, adc):
        folder = root/label
        folder.mkdir()
        with (folder/(label+".pnl")).open("x") as out:
            out.write(text)
        with (folder/(label+".adc")).open("xb") as out:
            out.write(adc)

    for run, name, cases in (("train", "x1y56", LOGIC), ("remote", "x38y4", REMOTE)):
        root = Path("/out", run)
        root.mkdir()
        for z in ("2", "3"):
            base = body(Path("/", run, z+".pnl").read_text())
            check("location x15y1_0;" in base, "GCLK re-export")
            adc = Path("/", run, z+".adc").read_bytes()
            for label, edits in cases.items():
                emit("z"+z+"_"+label, changed(base, name, z, BASIC, edits), adc)
        result[run] = 2*len(cases)

    base = body(Path("/pinned.pnl").read_text())
    adc = Path("/pinned.adc").read_bytes()
    root = Path("/out/chain")
    root.mkdir()
    for label, edits in HAND.items():
        text = base
        for z, fields in edits.items():
            text = changed(text, "x2y2", z, RIPPLE, fields)
        emit(label, text, adc)
    result["chain"] = len(HAND)
    root = Path("/out/breaks")
    root.mkdir()
    for n in range(5):
        emit("cut"+str(n), remove_links(base, [n]), adc)
    emit("none", remove_links(base, range(5)), adc)
    result["breaks"] = 6


TAPS = {"base": [], "a": [1], "b": [2], "c": [3], "all": [1, 2, 3], "restore": []}


def disconnect(text, x, rows):
    before, marker, rest = text.partition("\n\tnet _al_n0\n")
    check(marker and text.count(marker) == 1, "single ground")
    net, sep, others = rest.partition("\n\tnet ")
    for y in rows:
        tile = f"x{x}y{y}"
        end = before.index(f"\n\t\tlocation {tile}_3;")
        start = before.rindex("\n\tinstance ", 0, end)
        block = before[start:end]
        check("MODE:RIPPLE" in block and "DEMUX1:E" in block, "wrong adder site")
        name = block.strip().splitlines()[0].split()[1]
        for line in (f"{name}, e[1], [{x},{y}] ;",
                     f"{tile}.gnd,{tile}.e7;", f"{tile}.e7,{tile}.slice[3].e[1];"):
            entry = "\n\t\t\t"+line+"\n"
            check(net.count(entry) == 1, "missing ground input")
            net = net.replace(entry, "\n")
    return before+marker+net+sep+others


def taps(result):
    root = Path("/out/taps")
    root.mkdir()
    for tag, x in (("hand", 2), ("other", 3)):
        text = Path("/"+tag+".pnl").read_text()
        adc = Path("/"+tag+".adc").read_bytes()
        for name, rows in TAPS.items():
            key = tag+"_"+name
            folder = root/key
            folder.mkdir()
            with (folder/(key+".pnl")).open("x") as stream:
                stream.write(disconnect(text, x, rows))
            with (folder/(key+".adc")).open("xb") as stream:
                stream.write(adc)
        result[tag] = len(TAPS)
