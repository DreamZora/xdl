"""Check the exact library and instance set, not just successful elaboration."""
from io import BytesIO
import json
from pathlib import Path
from shutil import copytree
from subprocess import check_output
import tarfile

from experiments.rtl_map.audit import require
from experiments.stage6b.cases import CASES
from experiments.stage7a.runner import check_hierarchy, invoke, success
from experiments.stage8c.hardware import FILES
from experiments.stage46e import CASES as CROSSINGS
from experiments.stage46e.project import hierarchy
from experiments.stage46i import CASES as TABLES
from experiments.stage46i.project import graph

from .. import migrate_snapshot
from .ram import HERE, LIB

BASE = "728c782b"
LEVEL = next(c for c in CASES if c.name == "level")
NAMES = dict(XBankSplit="bank_split", XMaskedReadOld="masked_read_old",
             XMaskedReadNew="masked_read_new", XEventBridge="event_sync",
             XAsyncFifo="async_queue", XLevelSync="level_sync", XResetReady="reset_ready")


def archive(place):
    data = check_output(["git", "archive", BASE, "experiments/stdlib",
                         "experiments/stage46e", "experiments/stage46i",
                         "examples/stage46i", "examples/clocks/level.xdl"], cwd=HERE.parents[3])
    with tarfile.open(fileobj=BytesIO(data)) as tree:
        tree.extractall(place, filter="data")
    migrate_snapshot(place)


def names(c, mode):
    if mode == "inline":
        return {c.top: {}}
    if c in TABLES:
        children = graph(c, True)[c.top]
    elif c in CROSSINGS:
        children = hierarchy(c, True)[c.top]
    else:
        children = {"flag": "std$cdc$$XLevelSync"}
    if mode == "trial":
        def rename(symbol):
            root, tail = symbol.split("$$")
            old, *params = tail.split("$")
            group = root.split("$")[1]
            return f"trial${group}$$" + "$".join([NAMES[old], *params])
        children = {site: rename(symbol) for site, symbol in children.items()}
    return {c.top: children, **{child: {} for child in children.values()}}


def prepare(work, compiler, old, c, mode):
    filename = c.top + ".xum"
    if mode == "trial":
        source = (HERE / filename).read_text()
    elif c == LEVEL:
        if mode == "inline":
            source = (old / "examples/clocks/level.xum").read_text()
        else:
            # Hold this new consumer fixed and change only the import and member.
            source = (HERE / filename).read_text().replace("trial.cdc", "std.cdc")
            source = source.replace("cdc.level_sync", "cdc.XLevelSync")
    else:
        folder = "stage46i" if c in TABLES else "stage46e"
        path = old / "experiments" / folder
        if mode == "inline":
            path /= "reference"
        elif c in TABLES:
            path = old / "examples" / folder
        source = (path / filename).read_text()
    (work / filename).write_text(source)
    cmd = [compiler, filename]
    if mode != "inline":
        copytree(LIB if mode == "trial" else old / "experiments/stdlib", work / "lib")
        cmd += ["--library-root", "lib"]
    return cmd


def export(work, cmd, c, mode):
    success(invoke(work, cmd, "--emit", "netmap", "-o", "map.json"))
    data = json.loads((work / "map.json").read_text())
    check_hierarchy(data["definitions"], names(c, mode))
    for name, body in data["definitions"].items():
        if name == c.top:
            require(body["source"] == cmd[1], "wrong top source")
            continue
        root, tail = name.split("$$")
        member, *args = tail.split("$")
        key = root.replace("$", "/")
        module = "trial" if root.startswith("trial$") or member == "XLevelSync" else "std"
        source = Path("lib") / module / (member + ".xum")
        require((work / body["source"]).resolve() == (work / source).resolve()
                and f"lib/{key}.xum" in data["sources"], f"unexpected source for {name}")
        expected = {k: int(v) for k, v in zip(args[::2], args[1::2], strict=True)}
        require(body["parameters"] == expected, f"{name} parameter mismatch")
    verify = ["--verify-map", "map.json"]
    for fmt, path in FILES.items():
        success(invoke(work, cmd, "--emit", fmt, "-o", path))
        verify.extend(["--verify-" + fmt, path])
    checked = json.loads(success(invoke(work, cmd, *verify)))
    require(checked == dict(ok=True, top=c.top, verified=["map", *sorted(FILES)]), "stale map")
    return data
