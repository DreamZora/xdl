"""Create isolated projects and verify the actual bound clock and reset pins."""
import json
from pathlib import Path

from experiments.legacy_release import source as v1_source
from ..rtl_map.audit import require, token
from ..stage5.runner import edit
from ..stage7a.runner import check_hierarchy, invoke, success
from ..stage7d.measure import digest
from ..stage8c.hardware import FILES as OUTPUTS
from ..stage22.project import definition
from . import BIND, FILES, HERE, STD


def prepare(work, binary, case, grouped=True):
    filename = case.name+".xum"
    source = HERE if grouped else HERE/"reference"
    (work/filename).write_bytes((source/filename).read_bytes())
    cmd = [binary, filename]
    if grouped:
        (work/STD).mkdir(parents=True)
        for path in FILES:
            (work/path).write_bytes(v1_source(path).read_bytes())
        cmd += BIND
    return cmd


def hierarchy(c, grouped):
    if not grouped:
        return {c.top: {}}
    fifo, event = c.channels
    children = {fifo: definition("crossing", "XAsyncFifo", W=c.width, D=c.depth),
                event: definition("crossing", "XEventBridge"),
                "warm": definition("crossing", "XResetReady", N=c.guard)}
    return {c.top: children, **{child: {} for child in children.values()}}


def controls(case):
    a, b = case.clocks
    fifo, event = case.channels
    return {fifo: {"src": ("clk_src", a), "dst": ("clk_dst", b)},
            event: {"src": ("clk_src", b if case.reverse else a),
                    "dst": ("clk_dst", a if case.reverse else b)},
            "warm": {"local": ("clk", b if case.reverse else a)}}


def audit(work, cmd, case, grouped):
    sources = [Path(cmd[1])] + (FILES if grouped else [])
    hashes = {str(p): digest(work/p) for p in sources}
    success(invoke(work, cmd, "--emit", "netmap", "-o", "map.json"))
    m = json.loads((work/"map.json").read_text())
    expected = hierarchy(case, grouped)
    require(m["top"] == case.top and m["sources"] == hashes, "source set")
    check_hierarchy(m["definitions"], expected)
    top = m["definitions"][case.top]
    for domain, clock in zip(case.domains, case.clocks, strict=True):
        item = top["domains"][domain]
        require(item["clock"] == clock and item["edge"] == "rising" and item["reset"] == dict(
            signal="rst_n", release_stages=2, mode="async_sync",
            priority="before_update", active_high=False), "external controls")
    for site, name in expected[case.top].items():
        item = m["definitions"][name]
        module = name.split("$$")[1].split("$")[0]
        require(item["source"] == str(STD/(module+".xum")) and
                token((work/item["source"]).read_bytes().splitlines(), item["at"]).decode() == module,
                "library declaration")
        call = top["instances"][site]
        require(token((work/cmd[1]).read_bytes().splitlines(), call["source"]).decode() == site
                and call["pins"]["rst_n"]["references"] == ["rst_n"], "instance or reset")
        for domain, (pin, clock) in controls(case)[site].items():
            info = item["domains"][domain]
            require(call["pins"][pin]["references"] == [clock] and info["clock"] == pin
                    and info["edge"] == "rising" and info["reset"] == dict(signal=f"xumi${domain}$reset",
                    release_stages=0, mode="async", priority="before_update", active_high=True),
                    "child reset chain")
    verify = ["--verify-map", "map.json"]
    for target, filename in OUTPUTS.items():
        success(invoke(work, cmd, "--emit", target, "-o", filename))
        require(m["outputs"][target]["sha256"] == digest(work/filename), "output digest")
        verify.extend([f"--verify-{target}", filename])
    result = json.loads(success(invoke(work, cmd, *verify)))
    require(result == dict(ok=True, top=case.top, verified=["map", *sorted(OUTPUTS)]), "map checks")
    return dict(sources=hashes, paths=m["paths"], outputs=m["outputs"])


def change(path, old, new):
    path.write_text(edit(path.read_text(), old, new))
