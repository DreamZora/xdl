"""Record each distinct trial, including the explicit control for both revisions."""
from concurrent.futures import ProcessPoolExecutor

from .execute import evaluate
from .oracle import FAULTS, LOG_FAULTS


def run_one(job):
    name, args = job
    return name, evaluate(**args)


def runs(jobs, quick):
    matrix = {}
    for label, style in (("current", "explicit"), ("trial", "explicit"),
                         ("typed", "typed"), ("suffix", "suffix")):
        for width, log in ((4, False), (5, False), (4, True)):
            name = label + ("-log" if log else f"-w{width}")
            matrix[name] = dict(style=style, width=width, log=log, historical=label != "current", quick=quick)
    for fault in (*FAULTS, *LOG_FAULTS):
        for style in ("explicit", "typed", "suffix"):
            key = fault if style == "explicit" else style+"-"+fault
            matrix[key] = dict(fault=fault, style=style, historical=style != "explicit",
                               log=fault in LOG_FAULTS, quick=quick)
    result = {}
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        for name, trial in pool.map(run_one, matrix.items()):
            result[name] = trial
            print(name, trial["samples"], flush=True)
    for case in ("w4", "w5", "log"):
        original = result["current-"+case]
        for label in ("trial", "typed", "suffix"):
            alt = result[label+"-"+case]
            if alt["inputs"] != original["inputs"] or alt["samples"] != original["samples"]:
                raise ValueError(f"unpaired stimuli {label} {case}")
    return result
