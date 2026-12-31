"""Audit default instances against the original calls and independent 91 pin vectors."""
import argparse
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from ...evidence import snapshot
from ...legacy_patch import release_tree
from ...patch_migration.trials import wrapper
from ...rtl_map.audit import require
from ...stage13.hardware import logic
from ...stage78lang.replay import call
from . import BASE, FORMATS, LIB, ROOT, compile_xumi, migrate_snapshot


def lower(name):
    special = {"XAsyncFifo": "async_queue", "XEventBridge": "event_sync"}
    return special.get(name, re.sub(r"(?<!^)(?=[A-Z])", "_", name[1:]).lower())


def inventory():
    skip = {"stored", "extend", "narrow", "round_even", "mask_merge", "delay",
            "fifo", "sync_fifo", "cut_ready", "skid"}
    sources = ("experiments/stdlib/std", "experiments/stdlib/trial")
    with snapshot("728c782bea974c463f9dd6f922331a5426446f8a19ad6d04d7c2524ed38f575f", *sources) as original:
        migrate_snapshot(original)
        def modules(tree):
            return {path.relative_to(tree): path.read_bytes() for src in sources
                    for path in (tree / src).rglob("*.xum")}
        require(modules(ROOT) == modules(original), "default library source differs from 728c782b")
    actual = {(p.stem, name) for p in (LIB / "trial").glob("*.xum")
              for name in re.findall(r"^    export (\w+) from", p.read_text(), re.M)}
    done = set()
    for desc in sorted((BASE / "std").glob("[a-z]*.xum")):
        for old, path in re.findall(r'export (\w+) from "([^"]+)"', desc.read_text()):
            name = lower(old)
            if name in skip:
                continue
            key = desc.stem
            require((key, name) in actual and name not in done, name)
            yield key, old, (desc.parent / path).resolve(), name
            done.add(name)
    require(len(actual) == len(done) == 35, actual)


def check(work, exe, key, name, path, lib, rows, events):
    from ...release_std.boundaries import drive
    caller = work / "Caller.xum"
    text = wrapper(key, name, path.read_text()).replace("as Lib", "as unit_lib").replace("Lib.", "unit_lib.")
    caller.write_text(text)
    cmd = [exe, caller, "--library-root", lib]
    compile_xumi(work, exe, caller, "--emit", "ir", error="E_IMPORT")
    defs = json.loads(compile_xumi(work, *cmd, "--emit", "ir"))["definitions"]
    top = defs["Caller"]
    child = defs[top["instances"]["device"]["definition"]]
    require(Path(child["source"]).resolve() == path, (path, child["source"]))
    require(child["signature"]["parameters"] == top["signature"]["parameters"], name)
    drive(cmd, rows, events)
    for fmt in FORMATS:
        text = compile_xumi(work, *cmd, "--emit", fmt)
        require(text.strip(), (name, fmt))
        if fmt == "sv":
            (work / "design.sv").write_text(text)
    result = dict(params=child["signature"]["parameters"], samples=len(rows), events=events,
                  definitions=len(defs), nodes=sum(len(unit["nodes"]) for unit in defs.values()))
    if key.split(".")[-1] in {"bits", "coding"}:
        call(work, "yosys", "-q", "-p", "read_verilog -sv design.sv; synth -top Caller -flatten "
             "-noabc; check -assert; scc -expect 0; write_json cells.json")
        result["sv"] = logic(json.loads((work / "cells.json").read_text())["modules"]["Caller"])
        require(not result["sv"]["flops"], name)
    return result


def audit(exe):
    with release_tree(catalog=True):
        from ...stage91.library.probes import EVENTS, defaults
        probes = defaults()
    results = {}
    with TemporaryDirectory() as tmp:
        for key, old, path, name in inventory():
            rows, events = probes[old], old in EVENTS
            before = check(Path(tmp), exe, "std."+key, old, path, BASE, rows, events)
            new = LIB / "trial" / (name + ".xum")
            after = check(Path(tmp), exe, "trial."+key, name, new, LIB, rows, events)
            require(before["params"] == after["params"], name)
            results[name] = dict(key="trial."+key, old=old, baseline=before, candidate=after)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    args = parser.parse_args()
    print(json.dumps(audit(args.compiler.resolve()), sort_keys=True, indent=2))
