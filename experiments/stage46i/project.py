"""Inspect logical library identity, actual RAM bindings and error handling."""
import json
from pathlib import Path

from experiments.legacy_release import source as v1_source
from ..rtl_map.audit import require, token
from ..stage5.runner import edit
from ..stage7a.runner import check_hierarchy, invoke, success
from ..stage7d.measure import digest
from ..stage8c.hardware import FILES as OUTPUTS
from ..stage22.project import definition
from . import BIND, EXAMPLES, FILES, HERE, LIB, LINE


def prepare(work, compiler, c, library):
    top = c.name+".xdl"
    source = EXAMPLES if library else HERE/"reference"
    (work/top).write_bytes((source/top).read_bytes())
    if library:
        (work/LIB).mkdir(parents=True)
        for file in FILES:
            (work/file).write_bytes(v1_source(file).read_bytes())
    return [compiler, top, *(BIND if library else [])]


def graph(c, library):
    children = {}
    if library:
        for site in (["col"] if c == LINE else ["rd", "wr"]):
            children[site] = definition("memory", "XBankSplit", L=c.low, H=c.high)
        for name, depth in zip(("line", "edge") if c == LINE else ("base", "paths"),
                               (c.low, c.high), strict=True):
            children[name] = definition("memory", c.member, W=c.width, D=depth)
    return {c.top: children, **{name: {} for name in children.values()}}


def export(work, cmd, c, library, fault=None):
    files = [Path(cmd[1])]+(FILES if library else [])
    sources = {str(f): digest(work/f) for f in files}
    success(invoke(work, cmd, "--emit", "netmap", "-o", "map.json"))
    data = json.loads((work/"map.json").read_text())
    require(data["top"] == c.name and data["sources"] == sources, "unexpected source identity")
    defs = data["definitions"]
    expected = graph(c, library)
    check_hierarchy(defs, expected)
    for site, name in expected[c.name].items():
        child = defs[name]
        member = name.split("$$")[1].split("$")[0]
        require(child["source"] == str(LIB/(member+".xdl")), "wrong library member")
        call = defs[c.name]["instances"][site]
        require(token((work/cmd[1]).read_bytes().splitlines(), call["source"]).decode() == site,
                "wrong call site")
        if member == c.member:
            for field in ("clk", "rst", "mask"):
                require(call["pins"][field]["references"] == [field], field)
    depths = []
    for item in defs.values():
        for ram in item.get("memories", {}).values():
            depths.append(ram["depth"])
            read, write = ram["read"], ram["write"]
            mode = ("read_new" if c == LINE else "read_old") if fault == "policy" else c.mode
            require(ram["kind"] == "ram" and ram["width"] == c.width and ram["image"] is None
                    and ram["address_width"] == max(1, (ram["depth"]-1).bit_length())
                    and read["latency"] == 1 and read["mode"] == mode, "RAM metadata")
            require(write.get("mask") is None if fault == "mask" else
                    write["mask"]["references"] == ["mask"], "RAM mask")
            domain = item["domains"][ram["domain"]]
            require(domain["clock"] == "clk" and domain["edge"] == "rising"
                    and domain["reset"] == dict(active_high=True, mode="sync", signal="rst",
                                                priority="before_update", release_stages=0), "RAM clock")
    require(sorted(depths) == sorted([c.low, c.high]), "extra or missing RAM")
    verify = ["--verify-map", "map.json"]
    for fmt, filename in OUTPUTS.items():
        success(invoke(work, cmd, "--emit", fmt, "-o", filename))
        require(digest(work/filename) == data["outputs"][fmt]["sha256"], "mismatched output")
        verify.extend([f"--verify-{fmt}", filename])
    result = json.loads(success(invoke(work, cmd, *verify)))
    require(result == dict(ok=True, top=c.top, verified=["map", *sorted(OUTPUTS)]), "bad verification")
    return dict(sources=sources, paths=data["paths"], outputs=data["outputs"])


def invalid(work, cmd, c):
    member = work/LIB/(c.member+".xdl")
    write = "write cells(waddr, wdata, we, mask)"
    failures = {}
    for name, old, new, code in (
        ("width", "we, mask)", "we, we)", "E_TYPE"),
        ("depth", "depth D", "depth 0", "E_RAM"),
        ("zero_bank", f"M.XBankSplit[L = {c.low}", "M.XBankSplit[L = 0", "E_PARAM"),
        ("extra_write", write, write+"\n        "+write, "E_RAM"),
        ("extra_read", write, "port more = read_old(cells, raddr, re)\n        "+write, "E_RAM"),
    ):
        filename = work/cmd[1] if name == "zero_bank" else member
        source = filename.read_text()
        changed = source.replace(old, new, 1) if name == "zero_bank" else edit(source, old, new)
        filename.write_text(changed)
        errors = set()
        for fmt in OUTPUTS:
            r = invoke(work, cmd, "--emit", fmt, "-o", "invalid")
            require(r.returncode == 1 and not r.stdout and code+":" in r.stderr
                    and not (work/"invalid").exists(), f"{name} {r.stderr}")
            errors.add(r.stderr.strip())
        require(len(errors) == 1, "format-dependent diagnostics")
        failures[name] = errors.pop()
        filename.write_text(source)
    missing = invoke(work, cmd[:2])
    require(missing.returncode == 1 and not missing.stdout and "E_IMPORT:" in missing.stderr,
            "missing binding")
    failures["unbound"] = missing.stderr.strip()
    return failures
