"""Replay each 1.0.0 trial as an actual caller, including both clock domains."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from ..stage72 import require

HERE = Path(__file__).resolve().parent
EXPERIMENTAL = HERE.parent / "stdlib"
CATALOG = HERE.parent / "release_std/catalog.json"


def wrapper(key, name, original):
    # Preserve the old declaration and clock boundaries. Route every pin through
    # the imported module so the front end must instantiate it, not just parse it.
    head, body = original.split("module " + name, 1)[1].split("{", 1)
    inputs = re.findall(r"\bin (\w+)\s*:", head)
    outputs = re.findall(r"\bout (\w+)\s*:\s*(?:bit|uint\[[^\]]+\])\s*(?:@(\w+))?", head)
    require(inputs and outputs, name)
    lines = [f"import {key} as Lib", "module Caller" + head + " {"]
    lines.extend(re.findall(r"^    domain .+$", body, re.M))
    binding = ", ".join(f"{pin} = {pin}" for pin in inputs)
    clocks = re.findall(r"^    sync ([^{]+) \{", body, re.M) or [""]
    linked = []
    for index, clock in enumerate(clocks):
        if clock:
            lines.append(f"    sync {clock} {{")
        if index == 0:
            lines.append(f"        inst device = Lib.{name}({binding})")
        for pin, domain in outputs:
            if domain == clock or (not domain and not index):
                lines.append(f"        drive {pin} = device.{pin}")
                linked.append(pin)
        if clock:
            lines.append("    }")
    require(len(linked) == len(outputs), name)
    return "\n".join([*lines, "}", ""])


def invoke(work, compiler, root):
    return subprocess.run([compiler, "Caller.xdl", "--library-root", root, "--emit", "ir"],
                          cwd=work, capture_output=True, timeout=30, text=True)


def accepted(work, compiler, root, relative, name):
    reply = invoke(work, compiler, root)
    require(reply.returncode == 0 and not reply.stderr, (name, reply.stderr))
    ir = json.loads(reply.stdout)
    definitions = ir["definitions"]
    top = definitions["Caller"]
    instance = top["instances"]["device"]
    member = definitions[instance["definition"]]
    require(ir["top"] == "Caller" and set(top["instances"]) == {"device"}
            and Path(member["source"]).resolve(strict=True) == (root / relative).resolve(strict=True)
            and instance["outputs"].keys() == top["signature"]["outputs"].keys(), name)
    return top


def run(old, new):
    trials = {k for k, v in json.loads(CATALOG.read_bytes())["components"].items()
              if v["decision"] == "trial"}
    require(len(trials) == 42, "trial inventory")
    rows = {}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for public in sorted(trials):
            key, name = public.rsplit(".", 1)
            index = Path(*key.split(".")).with_suffix(".xdl")
            declarations = (old / "stdlib" / index).read_text()
            path, = re.findall(rf'export {name} from "([^"]+)"', declarations)
            relative = index.parent / path
            text = wrapper(key, name, (old / "stdlib" / relative).read_text())
            (work / "Caller.xdl").write_text(text)
            initial = accepted(work, old / "xdl", old / "stdlib", relative, public)
            failure = invoke(work, new / "xdl", new / "stdlib")
            require(failure.returncode == 1 and not failure.stdout, public)
            error = re.search(r": (E_[A-Z_]+): (.+)", failure.stderr)
            if key in ("std.numeric", "std.flow"):
                expected = "E_VISIBILITY", f"Lib does not export {name} "
            else:
                expected = "E_IMPORT", f"unbound library {key},"
            require(error and error[1] == expected[0] and error[2].startswith(expected[1]),
                    (public, failure.stderr))
            restored = accepted(work, new / "xdl", EXPERIMENTAL, relative, public)
            require(initial == restored, f"{public} caller interface or wiring")
            rows[public] = dict(error=error[1], caller=sha256(text.encode()).hexdigest())
    return dict(count=len(rows), errors=dict(Counter(row["error"] for row in rows.values())), rows=rows)
