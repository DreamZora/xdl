#!/usr/bin/env python3
"""Capture inputs to the final Linux static PIE link without changing rustc's linker setting."""
import json
import os
from pathlib import Path
import shutil
import sys

args = sys.argv[1:]
cc = os.environ["XDL_REAL_CC"]
if "-static-pie" in args and "-o" in args and "/release/deps/xdl-" in args[args.index("-o") + 1]:
    target = Path(os.environ["XDL_OBJECTS"])
    target.mkdir()
    linked = []
    for i, arg in enumerate(args):
        if arg.endswith(".rcgu.o"):
            path = Path(arg)
            shutil.copyfile(path, target / path.name)
            arg = "objects/" + path.name
        elif args[i - 1] == "-o":
            arg = "xdl"
        elif arg.endswith("/raw-dylibs"):
            if any(Path(arg).iterdir()):
                raise ValueError("unexpected raw dylibs")
            linked.pop()  # empty -L lookup
            continue
        linked.append(arg.replace(os.environ["XDL_SYSROOT"], "$RUST"))
    (target.parent / "args.json").write_text(json.dumps(linked, indent=2) + "\n")
    args += ["-Xlinker", "-Map=" + os.environ["XDL_MAP"]]
os.execv(cc, [cc, *args])
