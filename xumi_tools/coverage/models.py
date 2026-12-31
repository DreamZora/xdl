"""Inspect reachable, parameter-specialized models in an isolated file snapshot."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from . import decode, require


def run(work, *args):
    subprocess.run(args, cwd=work, check=True, timeout=60, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def active(modules, top, expected):
    # Deferred Verilog parsing also leaves unused abstract black boxes in
    # the JSON. Check only modules reached from this particular design.
    reached, black = set(), set()
    todo = [top]
    while todo:
        name = todo.pop()
        if name in reached:
            continue
        reached.add(name)
        body = modules[name]
        attrs = body["attributes"]
        if any(int(attrs.get(k, "0"), 2) for k in ("blackbox", "whitebox")):
            black.add(attrs.get("hdlname", name))
        for cell in body["cells"].values():
            if cell["type"] in modules:
                todo.append(cell["type"])
    types = Counter()
    for cell in modules[top]["cells"].values():
        kind = cell["type"]
        types[modules[kind]["attributes"].get("hdlname", kind)] += 1
    require(types == expected, "elaborated cells disagree with mapped design")
    return sorted(black)


def elaborate(work, plan, netlist):
    m, top = plan["model"], plan["top"]
    (work/"mapped.json").write_bytes(netlist)
    # Both tools see the same preprocessed vendor view. No user strings
    # from the contract are substituted into a shell or free-form script.
    defines = ["-D"+k for k in m["defines"]]
    run(work, "iverilog", "-g2012", "-E", "-o", "models.v", *defines,
        "-I", "pinned", *["pinned/"+name for name in m["sources"]])
    run(work, "yosys", "-qp", "read_json mapped.json; write_verilog -noattr dut.v")
    run(work, "iverilog", "-g2012", "-s", top, "-o", "elaborated", "models.v", "dut.v")
    run(work, "yosys", "-qp", "read_verilog -defer models.v dut.v; "
        f"hierarchy -check -top {top}; proc; write_json expanded.json")
    modules = decode((work/"expanded.json").read_bytes())["modules"]
    return active(modules, top, plan["cells"])


def write_snapshot(work, snapshots):
    (work/"pinned").mkdir()
    for name, raw in snapshots.items():
        for line in raw.splitlines():
            if b"`include" in line:
                match = re.fullmatch(rb'\s*`include\s+"([A-Za-z0-9_.-]+)"\s*', line)
                require(match and match[1].decode() in snapshots, "unbound model include")
        (work/"pinned"/name).write_bytes(raw)


def models(plan, root, netlist, execute):
    files = plan["model"]["files"]
    snapshots, hashes, missing = {}, {}, []
    for path in files:
        try:
            snapshots[path] = (root/path).read_bytes()
        except OSError:
            missing.append(path)
            continue
        hashes[path] = sha256(snapshots[path]).hexdigest()
    if missing:
        return dict(status="missing_model", files=hashes, missing=sorted(missing))
    if hashes != files:
        return dict(status="model_mismatch", files=hashes)
    if not execute:
        return dict(status="files_checked", files=hashes)
    with TemporaryDirectory(prefix="xumi-coverage-") as tmp:
        work = Path(tmp)
        write_snapshot(work, snapshots)
        try:
            boxes = elaborate(work, plan, netlist)
        except subprocess.CalledProcessError as exc:
            return dict(status="elaboration_failed", files=hashes, tool=exc.cmd[0],
                        error=exc.stderr.decode(errors="replace")[-1024:])
        except (OSError, subprocess.TimeoutExpired) as exc:
            return dict(status="tool_unavailable", files=hashes, error=str(exc))
    return dict(status="blackbox" if boxes else "elaborated", files=hashes, blackboxes=boxes)
