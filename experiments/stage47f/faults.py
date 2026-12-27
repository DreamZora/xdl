"""Real source diagnostics and one semantic counterexample."""
import json
import re
import subprocess

from ..stage30c.measure import run
from . import command, require
from .purity import rejection

HEADER = "module T(in x:uint[8],out y:uint[8]) { "
USER = "import acme.codec as A\n"
STD = "import std.coding as A\n"
SOURCES = {
    "private_user": ("E_VISIBILITY", USER+HEADER+"inst z = A.Encoder[W=8](x=x) drive y=z.code }"),
    "private_std": ("E_VISIBILITY", STD+HEADER.replace("y:uint[8]", "y:uint[4]")+
                    "inst z = A.XCount8(octet=x) drive y=z.count }"),
    "double": ("E_IMPORT", USER+"import acme.codec as B\n"+HEADER+"drive y=x }"),
    "cycle": ("E_CYCLE", HEADER+"inst z = T(x=x) drive y=z.y }"),
    "function": ("E_CALL", HEADER+"drive y = encode(x) }"),
    "width_user": ("E_TYPE", USER+HEADER+"inst z = A.Encode[W=5](x=x) drive y=z.code }"),
    "width_std": ("E_TYPE", STD+HEADER+"inst z = A.XBinaryToGray[W=5](binary=x) drive y=z.gray }"),
    "width_inline": ("E_TYPE", HEADER+"drive y = slice(x,4,0) }"),
}


def failure(work, *cmd):
    proc = subprocess.run(cmd, cwd=work, text=True, capture_output=True, timeout=30)
    require(proc.returncode == 1, (cmd, proc.returncode, proc.stderr[:300]))
    return proc.stderr


def probe(work, engines):
    exe = engines["interpreter"]
    args = command(exe, "user")
    faults = {}
    for label, (expected, body) in SOURCES.items():
        (work/"T.xdl").write_text(body+"\n")
        msg = failure(work, exe, "T.xdl", *args[6:], "--emit", "ir")
        m = re.match(r"T\.xdl:(\d+):(\d+): (\w+):", msg)
        require(m and m[3] == expected, msg)
        faults[label] = dict(line=int(m[1]), column=int(m[2]), code=m[3])
    bridge = json.loads(run(work, exe, "std/XEventBridge.xdl", "--emit", "ir"))
    faults["cross"] = rejection({"bridge": bridge}, "bridge", "multiple domains")
    top = work/"Twin.xdl"
    text = top.read_text()
    try:
        top.write_text(text.replace("bit_at(advance, 1)", "bit_at(advance, 0)"))
        for engine, compiler in engines.items():
            msg = failure(work, *command(compiler, "user"), "--engine", engine, "--sim", "rows.jsonl")
            first = "E_MISMATCH: sample 3 phase=after signal=ready expected=1 actual=3"
            require(first in msg, msg)
            faults[engine] = first
    finally:
        top.write_text(text)
    return faults
