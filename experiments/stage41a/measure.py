"""Run per-corner STA after freezing the mapped endpoints in each work directory."""
from concurrent.futures import ThreadPoolExecutor
import shutil
import subprocess

from xumi_tools.project import digest, encoded
from xumi_tools.timing import TYPICAL, opensta, require
from ..stage30c.measure import load
from . import BACKPRESSURE, export, synth


def prepare(work, create, compiler, models, lag, fmt):
    work.mkdir()
    info = create(work, lag)
    top, child, _ = info
    meta, limits = export(work, compiler, info, lag, fmt)
    physical, resources, area = synth(work, meta, limits, models)
    require(BACKPRESSURE in physical, "E_BACKPRESSURE", work)
    names = [top+".xum", child, "io.xumt", "design.sdc", "map.json", "design.il", "map.ys",
             "abc.constr", "mapped.v", "generic.ys", "map.lib"]
    inputs = dict(top=top, lag=lag, fmt=fmt, sha256={name: digest(work/name) for name in names})
    (work/"inventory.json").write_bytes(encoded(dict(inputs=inputs, physical=physical,
                                                      resources=resources, area=area)))
    return limits


def analyze(work, limits, corner, model, fault=False):
    snapshot = load(work/"inventory.json")
    inputs = snapshot["inputs"]
    label = "cut" if fault else corner
    view = work/label
    view.mkdir()
    shutil.copyfile(work/"mapped.v", view/"mapped.v")
    (view/"view.lib").write_bytes(model)
    sdc = limits.sdc
    pairs = snapshot["physical"]
    if fault:
        sdc += "set_false_path -from [get_ports ready_out] -to [get_ports ready_in]\n"
        pairs = [BACKPRESSURE]
    (view/"design.sdc").write_text(sdc)
    token, text = opensta.program(inputs["top"], limits, pairs, [inputs, corner, fault])
    (view/"run.tcl").write_text(text)
    with (view/"sta.log").open("w") as log:
        proc = subprocess.run(["sta", "-no_init", "-no_splash", "-exit", "run.tcl"],
                              cwd=view, stdout=log, stderr=subprocess.STDOUT, timeout=900)
    require(proc.returncode == 0, "E_TOOL", view)
    log = (view/"sta.log").read_text()
    try:
        report = opensta.parse(log, token, corner, limits, snapshot["resources"]["aliases"], pairs)
    except ValueError as exc:
        if not (fault and log.count("MISSING") == 2 and
                str(exc).startswith("E_COVERAGE:") and "ready_out -> ready_in" in str(exc)):
            raise
        report = dict(missing=2, diagnostic=str(exc))
    require(("missing" in report) == fault, "E_CUT", view)
    (view/"data.json").write_bytes(encoded(report))
    print(work.name, label, report.get("max", report), flush=True)


def execute(root, create, compiler, models, cases, jobs):
    def task(case):
        lag, fmt = case
        work = root/f"{lag}-{fmt}"
        limits = prepare(work, create, compiler, models, lag, fmt)
        analyze(work, limits, TYPICAL, models[TYPICAL], True)
        return [(work, limits, k, v) for k, v in models.items()]

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        schedule = [q for tasks in pool.map(task, cases) for q in tasks]
        futures = [pool.submit(analyze, *q) for q in schedule]
        for future in futures:
            future.result()
