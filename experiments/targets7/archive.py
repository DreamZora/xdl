"""Re-read raw reports, invalidate wrong provenance and reconstruct latency summaries."""
from dataclasses import asdict
import gzip
from hashlib import sha256
import json
import math
from statistics import median

from ..project_manifest.__main__ import digest
from ..stage7d.measure import digest as sha
from ..stage10.constraints import emit
from ..sta_probe.ihp.check import CASES as LIBS
from . import ASIC, CASES, PROJECT, fpga
from .backend import check_fpga, check_sta
from .run import inputs, MISSES, STAGES
from .speed import ARGS, GRADES, audit


def stats(rows):
    sample = sorted(rows)
    if not sample or sample[0] <= 0:
        raise ValueError("missing or negative measurement")
    return [round(x/1e6, 3) for x in (median(sample), sample[math.ceil(.95*len(sample))-1])]


def check_scene(edit, scene, env, reports):
    data = scene["frontend"]
    keys, result = scene["keys"], scene["results"]
    device = fpga(edit.part)
    if (scene["edit"] != asdict(edit) or keys != inputs(edit, data, env)
            or env["fpga"][edit.part] != device.lock() or env["asic"] != ASIC.lock()
            or env["libraries"] != {k: v for k, v, *_ in LIBS}):
        raise ValueError("stale target or analysis keys")
    netmap = data["netmap"]
    timing = [dict(file="period.xumt", sha256=sha(PROJECT.parent/f"p{edit.period}.xumt")),
              dict(file="ports.xumt", sha256=sha(PROJECT.parent/"ports.xumt"))]
    if (netmap["sources"] != {"PipeAdd.xum": sha256(edit.source().encode()).hexdigest()}
            or netmap["outputs"]["v"]["sha256"] != sha256(data["v"].encode()).hexdigest()
            or netmap["timing_files"] != timing or netmap["timing"] != data["timing"]
            or data["sdc"] != emit(data["timing"], "sdc", ASIC.toolchain.config["source_edges"])):
        raise ValueError("stale source, output or timing")
    for stage in ("asic_map", "fpga_map"):
        if result[stage]["sums"] != 256:
            raise ValueError("partial arithmetic")
    sta = check_sta(reports[keys["sta"]], result["asic_map"]["aliases"], edit.period, keys["sta"])
    if sta != result["sta"]:
        raise ValueError("changed STA result")
    for stage in ("place", "route"):
        actual = check_fpga(reports[keys[stage]], device.device.config, edit.period, stage=="route")
        if result[stage] != actual:
            raise ValueError(f"changed {stage} result")


def check(evidence, samples, speed):
    scenes, reports, env = (evidence[k] for k in ("scenes", "reports", "env"))
    if set(scenes) != {e.name for e in CASES} or len(reports) != 15:
        raise ValueError("wrong inventory")
    perf, timings = {}, {}
    pairs = samples["pairs"]
    if len(pairs) != 7*len(CASES) or len(samples["diagnostics"]["ns"]) != 101:
        raise ValueError("wrong number of samples")
    for j, edit in enumerate(CASES):
        name = edit.name
        scene = scenes[name]
        check_scene(edit, scene, env, reports)
        rows = pairs[j::len(CASES)]
        hits = [stage for stage in STAGES if stage not in MISSES[name]]
        for i, row in enumerate(rows):
            if (row["round"] != i or row["name"] != name or row["warm"]["hits"] != hits
                    or row["clean"]["hits"] or row["first"] != ("warm" if (i+j)%2 == 0 else "clean")
                    or row["clean"]["frontend"]["rebuilt"] != ["PipeAdd"]
                    or bool(row["warm"]["frontend"]["rebuilt"]) != (name in ("base", "logic", "restore"))
                    or row["warm"]["frontend"]["timing_rebound"] != (name in ("base", "tight", "logic", "restore"))):
                raise ValueError("wrong order or invalidation")
        perf[name] = {mode: {stage: stats(r[mode]["ns"][stage] for r in rows)
                             for stage in ("front", "keys", *STAGES, "total")} for mode in ("warm", "clean")}
        result = scene["results"]
        timings[name] = dict(l2_ps=result["place"]["slack_ps"], l3_ps=result["route"]["slack_ps"],
                             min_ns=result["sta"]["min"]["slack_ns"], max_ns=result["sta"]["max"]["slack_ns"])
    if (timings["base"]["l3_ps"] <= 0 or timings["tight"]["l3_ps"] >= 0
            or scenes["base"]["results"] != scenes["restore"]["results"]
            or scenes["base"]["keys"] != scenes["restore"]["keys"]):
        raise ValueError("wrong restore or missing violation")
    diag = samples["diagnostics"]
    if diag["diagnostic"]["code"] != "E_NAME" or diag["diagnostic"]["primary"]["line"] != 13:
        raise ValueError("missing source diagnostic")
    interactive = {k: {mode: stats(r[mode][k] for r in diag["ns"]) for mode in ("warm", "clean")}
                   for k in ("error", "repair")}
    if (speed["env"]["rtl"] != digest(scenes["base"]["frontend"]["v"])
            or speed["env"]["compiler"] != env["tools"]["xumi"] or speed["env"]["args"] != ARGS
            or len(speed["samples"]) != 21):
        raise ValueError("different speed design or count")
    grades = []
    for j, g in enumerate(GRADES):
        info = audit(speed["reports"][g], g)
        rows = speed["samples"][j::3]
        for i, row in enumerate(rows):
            if (row["grade"] != g or row["round"] != i or row["hit"] != (j==2)
                    or row["first"] != ("warm" if (i+j)%2==0 else "clean")):
                raise ValueError("wrong grade samples")
        grades.append(dict(grade=g, slack_ps=info["slack_ps"],
                           **{mode: stats(r[mode] for r in rows) for mode in ("warm", "clean")}))
    return dict(interactive=interactive, paired_ms=perf, timings=timings, speed=grades, peak_kib=samples["peak_kib"])


def read(folder):
    def compressed(name):
        return json.loads(gzip.decompress((folder/f"{name}.json.gz").read_bytes()))
    return compressed("evidence"), json.loads((folder/"samples.json").read_text()), compressed("speed")
