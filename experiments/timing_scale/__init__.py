"""Fixed L0 loads and independent path inventories for the timing expansion experiment."""
from hashlib import sha256
import json
import re

from ..n4b.scale import IMAGES, group, layout, project
from ..stage7d.measure import digest


def inventory(work, top):
    """Read only the simple inst/clock declarations in these fixed generators."""
    units = {}
    for path in work.glob("*.xum"):
        text = path.read_text()
        calls = re.findall(r"^\s*inst (\w+)\s*=\s*(\w+)", text, re.M)
        units[path.stem] = ("in clk: clock" in text, calls)

    def visit(module, path):
        for name, target in units[module][1]:
            here = path+"."+name
            yield here, target, units[target][0]
            yield from visit(target, here)

    return list(visit(top, top))


def deep(work):
    work.mkdir()
    for level in range(12):
        name = f"L{level}"
        child = f"L{level-1}"
        body = f"""inst a = {child}(clk = clk, x = x)
        inst b = {child}(clk = clk, x = a.y)
        drive y = b.y""" if level else "drive y = !x"
        (work/(name+".xum")).write_text(f"""module {name}(in clk: clock, in x:bit @d, out y:bit @d) {{
    domain d = rising(clk) reset none
    sync d {{
        {body}
    }}
}}
""")
    text = "clock clk = period(10ns, rise=0ns, fall=5ns)\n" * 15
    (work/"all.xumt").write_text("timing for L0 {\n"+text+"require hz(100000000) == frequency(clk)\n}\n")
    last = "L11"+".b"*11
    (work/"last.xumt").write_text("timing for "+last+" {\nclock clk = 11ns\n}\n")
    paths = inventory(work, "L11")
    if len(paths) != 4094 or paths[-1][0] != last or sum(x[1] == "L0" for x in paths) != 2048:
        raise ValueError("wrong repeated constraint tree")
    return "L11", paths, last


def n4b(work):
    project(work, 1007)
    paths = inventory(work, "Fabric")
    (work/"Fabric.xum").write_text(group("Fabric", layout(1008)))
    rejected = inventory(work, "Fabric")
    if (len(paths), sum(p[2] for p in paths), len(rejected)) != (65518, 43364, 65583):
        raise ValueError("wrong system replication")
    if (rejected[65536][0] != "Fabric.p62.p15.dma.engine"
            or sum(len(p) for p, _, _ in rejected[:65537]) != 2491349):
        raise ValueError("wrong first rejected site or path budget")
    return "Fabric", paths, rejected[65536][0]


def cases(work, kind, *, archived=False):
    top, paths, fault = (n4b if kind == "n4b" else deep)(work)
    n = kind == "n4b"
    files = sorted(p.name for p in work.glob("*.xum") if p.stem != top)
    normal = group(top, layout(1007)) if n else (work/"L11.xum").read_text()
    broken = group(top, layout(1008)) if n else normal
    board = f"timing for {top} {{ clock clk = 10ns }}\n"
    req = dict(version=1, top=top+".xum", libs=files, images=IMAGES if n else {},
               timing=["clock.xumt"] if n else ["clock.xumt", "all.xumt"])
    fail = req if n else req | dict(timing=[*req["timing"], "last.xumt"])
    updates = dict(base=(req, normal, board), edit=(req, normal, board.replace("10ns", "100MHz")),
                   failure=(fail, broken, board.replace("10ns", "100MHz")))
    data = {p.name: digest(p) for p in work.iterdir() if p.name != req["top"]}
    data["updates"] = updates
    # File names enter the request fingerprint. Reconstruct the archived names
    # only for the previous report, leaving current workload identities intact.
    payload = json.dumps(data, sort_keys=True)
    if archived:
        payload = payload.replace('.xumt"', '.xdlt"').replace('.xum"', '.xdl"')
    fingerprint = sha256(payload.encode()).hexdigest()
    expected = [(p, m) for p, m, clock in paths if clock]
    stats = dict(paths=len(paths), path_bytes=sum(len(p) for p, _, _ in paths), pins=len(expected),
                 checks=0 if n else 32768, fault=fault, inputs_sha256=fingerprint)
    return updates, expected, stats
