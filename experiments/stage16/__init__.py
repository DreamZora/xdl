"""Paired native interpreter measurements with checked N4b and a binary tree."""
import json
from hashlib import sha256

from ..n4b.scale import project, stimulus
from ..stage7d.measure import digest


def tree(work):
    """4096 stateful leaves in series. Inputs change even on consecutive resets."""
    files = []
    for level in range(13):
        name = "Fabric" if level == 12 else f"T{level}"
        child = f"T{level-1}"
        body = f"""inst a={child}(c=c,r=r,x=x)
            inst b={child}(c=c,r=r,x=a.y)
            drive y=b.y""" if level else """reg count:uint[32]=7
            next count=count +% 1
            drive y=x +% count"""
        source = f"""module {name}(in c:clock,in r:bit,in x:uint[32],out y:uint[32]) {{
        sync rising(c) reset high(r) {{
            {body}
        }}
    }}
"""
        path = work / f"{name}.xum"
        path.write_text(source)
        files.append(path.name)
    count = None
    rows = []
    for i in range(128):
        reset = i in (0, 55, 56)
        row = dict(inputs=dict(r=int(reset), x=i))
        if count is not None:
            row["before"] = dict(y=i+4096*count)
        count = 7 if reset else count+1
        rows.append(row | dict(expect=dict(y=i+4096*count)))
    (work / "vectors.jsonl").write_text("".join(json.dumps(row)+"\n" for row in rows))
    return ["Fabric.xum", *(arg for file in files[:-1] for arg in ("--lib", file))]


def fixture(work, name):
    if name == "tree":
        args = tree(work)
    else:
        n = int(name)
        _, args = project(work, n)
        stimulus(work, n, {16: None, 88: 94, 89: 4}[n])
    paths = {p.name: digest(p) for p in work.iterdir() if p.suffix in (".xum", ".hex", ".jsonl")}
    identity = sha256(json.dumps(paths, sort_keys=True).encode()).hexdigest()
    return args, identity
