"""Train from explicit controls; never use the residual positions to select a field."""
import json
from pathlib import Path
import re
import sys
import tomllib

from audit import command_values, unpack
from frames import check, parse
from pins import at, changes
from projection import frames
from readback import payload, reject

PERSIST = ("done", "init", "both")
ROUTES = (
    "x14y0.inck_2,x14y0.gclkiob_5",
    "x14y0.gclkiob_5,x19y0.gckiob_1",
    "x19y0.gckiob_1,x19y0.gckio1",
    "x19y0.gckio1,x19y0.vpmx1b",
    "x19y0.vpmx1b,x16y36.vtk25",
)


def body(path):
    text = path.read_text()
    return text[text.index("Pnl Version:"):]


def changed(text, old, new):
    check(text.count(old) == 1, "ambiguous source")
    return text.replace(old, new)


def remove(text, kind, name):
    begin = text.index("\n\t"+kind+" "+name+"\n")
    end = text.index("\n\t}\n", begin)+3
    return text[:begin]+text[end:]


def layouts(label):
    text = body(Path("/"+label+".pnl"))
    adc = Path("/"+label+".adc").read_text()
    yield "base", text, adc
    for option in PERSIST:
        modified = text
        for property_name in ("done", "init"):
            if option in (property_name, "both"):
                key = property_name.upper()+"_PERSISTN:"
                modified = changed(modified, key+"ENABLE", key+"DISABLE")
        yield option, modified, adc
    if label in ("hand", "serial"):
        for port in ("clk", "key_n"):
            net = port+"_dup_1"
            start = text.index("\n\tnet "+net+"\n")
            detached = remove(text, "net", net)
            yield port+"_without_net", detached, adc
            terminal, = [line for line in text.splitlines(keepends=True) if line.startswith("\t\tinput "+port+" ")]
            rule, = [line for line in adc.splitlines(keepends=True) if "{"+port+"}" in line]
            inst, = re.findall(r"^\s*(\S+), di, \[\d+,\d+\] ;$", text[start:text.index("\n\t}\n", start)], re.M)
            absent = remove(detached, "instance", inst)
            yield port+"_absent", changed(absent, terminal, ""), changed(adc, rule, "")
        for i, edge in enumerate(ROUTES):
            yield "edge"+str(i), changed(text, "\t\t\t"+edge+";\n", ""), adc
    yield "restore", text, adc


def prepare():
    counts = {}
    for label in ("simple", "hand", "serial"):
        total = 0
        for name, pnl, adc in layouts(label):
            for ext, data in ((".pnl", pnl), (".adc", adc)):
                with Path("/data", label+"_"+name+ext).open("x") as stream:
                    stream.write(data)
            total += 1
        counts[label] = total
    return counts


if __name__ == "__main__":
    print(json.dumps({"prepare":prepare}[sys.argv[1]](), indent=2))
