"""Public implicit-edge workloads; only the test driver runs Python."""
from pathlib import Path
from shutil import copyfile

from ..stage7d.engine_errors import observations
from .oracle import IMAGES

HERE = Path(__file__).resolve().parent
CASES = ("palette", "capture")
ENGINES = ("interpreter", "orc")


def prepare(root):
    for name in ("palette.xdl", "capture.xdl", "samples.jsonl", "trouble.jsonl", "short.jsonl",
                 *IMAGES.values()):
        copyfile(HERE / name, root / name)


def request(case, engine, stimulus):
    images = IMAGES if case == "palette" else {}
    return dict(version=1, top=case + ".xdl", engine=engine, sim=stimulus, images=images)


def success(case, engine, rows, hit):
    n = len(rows)
    end = dict(status="ok", samples=n, checked=n, engine=engine)
    return dict(version=1, ok=True, artifacts={}, top=case, timing_rebound=not hit,
                rebuilt=[] if hit else [case], reused=[case] if hit else [],
                plan_reused=hit, trace=observations(rows) + [end])
