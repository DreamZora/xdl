"""Interleaved cold and warm jobs. No external artifact survives a round."""
from contextlib import nullcontext
from dataclasses import asdict
import gzip
import json
from pathlib import Path
import resource
import shutil
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ..project_manifest.__main__ import canonical, digest
from ..stage7d.measure import digest as sha
from ..stage10.analyze import TCL
from ..stage10.build import bind
from . import ASIC, CASES, HERE, TYP, fpga
from .backend import ICE, MAP, check_fpga, check_sta, pnr, sta, synth, tools, verify
from .front import diagnostics, frontend, save, server

STAGES = ("asic_map", "sta", "fpga_map", "place", "route")
MISSES = dict(base=STAGES, low=STAGES[2:], ultra=STAGES[2:], fast=("sta",), slow=("sta",),
              tight=("sta", "place", "route"), logic=STAGES, restore=())


def inputs(edit, data, env):
    """Nothing from the inspection result can select a reusable input."""
    cfg = fpga(edit.part).device.config
    tools = env["tools"]
    mapper = {k: tools[k] for k in ("yosys", "yosys-abc")}
    rtl = digest(data["v"])
    ice = env["fpga"][edit.part]
    asic = env["asic"]
    am = digest(["asic_map", rtl, MAP, mapper, asic, env["libraries"][TYP]])
    fm = digest(["fpga_map", rtl, ICE.format(cfg["synth"]), mapper,
                 ice["packages"][ice["selected"]["primitive"]]])
    return dict(asic_map=am, fpga_map=fm,
                sta=digest(["sta", am, data["sdc"], tools["sta"], sha(TCL),
                            env["libraries"][edit.corner], data["netmap"]["definitions"]]),
                **{name: digest([name, fm, ice, tools["nextpnr-ice40"], edit.period])
                   for name in ("place", "route")})


def restore(entry, key):
    if entry["key"] != key or digest(entry["payload"]) != entry["sha256"]:
        raise ValueError("stale or damaged artifact")
    return entry["payload"]


def execute(work, edit, compiler, session, cache, setup):
    model, libs, env = setup
    latencies, hits, results, raw = {}, [], {}, {}
    start = perf_counter_ns()
    save(work.parent if session else work, edit)
    with (nullcontext(session) if session else server(work, compiler)) as proc:
        data, reuse = frontend(proc, edit)
        latencies["front"] = perf_counter_ns()-start
    mark = perf_counter_ns()
    dev = fpga(edit.part)
    keys = inputs(edit, data, env)
    if dev.lock() != env["fpga"][edit.part] or ASIC.lock() != env["asic"]:
        raise ValueError("target changed in a frozen run")
    latencies["keys"] = perf_counter_ns()-mark

    def stage(name, build, audit):
        before = perf_counter_ns()
        key = keys[name]
        if key in cache:
            hits.append(name)
        else:
            payload = build()
            cache[key] = dict(key=key, sha256=digest(payload), payload=payload)
        value = restore(cache[key], key)
        results[name] = audit(value)
        latencies[name] = perf_counter_ns()-before
        if name in ("sta", "place", "route"):
            raw[key] = value
        return value

    # A new scratch folder per stage also on hits; no stale neighboring files.
    def scratch(stage):
        path = work/stage
        path.mkdir()
        (path/"design.v").write_text(data["v"])
        return path

    def check_asic(value):
        top, summary = verify(a, value, libs[TYP], edit.flip)
        summary["aliases"] = bind(top, data["netmap"], ASIC.primitive.config)
        return summary

    a = scratch("asic")
    mapped = stage("asic_map", lambda: synth(a, MAP, libs[TYP]), check_asic)
    aliases = results["asic_map"]["aliases"]
    stage("sta", lambda: sta(a, libs[edit.corner], mapped["net"], data["sdc"], aliases, keys["sta"]),
          lambda log: check_sta(log, aliases, edit.period, keys["sta"]))
    f = scratch("ice")
    cfg = dev.device.config
    mapped = stage("fpga_map", lambda: synth(f, ICE.format(cfg["synth"])),
                   lambda value: verify(f, value, model, edit.flip)[1])
    for name in ("place", "route"):
        where = scratch(name)
        routed = name == "route"
        stage(name, lambda: pnr(where, dev, mapped["data"], edit.period, routed),
              lambda value: check_fpga(value, cfg, edit.period, routed))
    latencies["total"] = perf_counter_ns()-start
    expected = MISSES[edit.name] if session else STAGES
    misses = tuple(name for name in STAGES if name not in hits)
    if misses != expected:
        raise ValueError(f"{edit.name}: actual {misses}, expected {expected}")
    row = dict(ns=latencies, hits=hits, frontend=reuse)
    return row, dict(edit=asdict(edit), keys=keys, results=results, frontend=data), raw


def measure(compiler, libs, out, rounds, reps):
    out.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=out) as tmp:
        root = Path(tmp).resolve()
        tool = Path(shutil.copy2(compiler, root/"xumi"))
        setup = tools(tool, libs)
        diag = diagnostics(root, tool, reps)
        evidence = dict(env=setup[2], scenes={}, reports={})
        rows = []
        for i in range(rounds):
            cache = {}
            with server(root, tool) as child:
                for j, edit in enumerate(CASES):
                    row = dict(round=i, name=edit.name)
                    row["first"] = "warm" if (i+j) % 2 == 0 else "clean"
                    for mode in (row["first"], "warm" if row["first"]=="clean" else "clean"):
                        warm = mode == "warm"
                        with TemporaryDirectory(dir=root) as task:
                            work = Path(task)
                            row[mode], scene, reports = execute(
                                work, edit, tool, child if warm else None, cache if warm else {}, setup)
                        original = evidence["scenes"].setdefault(edit.name, scene)
                        if scene != original:
                            diff = [k for k in STAGES if scene["results"][k] != original["results"][k]]
                            raise ValueError(f"{i}/{mode}/{edit.name} disagreement {diff}")
                        for key, report in reports.items():
                            if report != evidence["reports"].setdefault(key, report):
                                raise ValueError(f"non-repeatable raw report {key}")
                    rows.append(row)
                    print(f"{i+1} {edit.name}: {row['warm']['hits']}", flush=True)
        rss = {k: resource.getrusage(who).ru_maxrss for k, who in
               [("python", resource.RUSAGE_SELF), ("max_child", resource.RUSAGE_CHILDREN)]}
        (out/"evidence.json.gz").write_bytes(gzip.compress(canonical(evidence).encode(), mtime=0))
        (out/"samples.json").write_text(canonical(dict(diagnostics=diag, pairs=rows, peak_kib=rss))+"\n")
