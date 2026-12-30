"""Time independent verification in parallel, without showing private feedback."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from threading import Lock
from time import monotonic_ns

from .packets import HERE, schedule
from .trial import design


def inputs(domain, task, source, work, *, folder=None):
    if folder is None:
        folder = HERE / domain
    spec = json.loads((folder / task / "case.json").read_text())
    for path in (folder / "project").glob("*.xdl"):
        start = folder / task / "start" / path.name
        chosen = start if start.exists() else path
        if path.name in spec["edit"] and (source / path.name).exists():
            chosen = source / path.name
        if chosen.is_symlink() or not chosen.is_file():
            raise ValueError(f"expected ordinary file {chosen}")
        shutil.copyfile(chosen, work / path.name)
    return spec


def verify(exe, domain, task, source, *, orc=False, hardware=False, folder=None, scorer=None):
    if scorer is None:
        scorer = import_module(f"experiments.stage165.{domain}.oracle")
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        spec = inputs(domain, task, source, work, folder=folder)
        top, *libs = design(spec, work)
        check = subprocess.run([exe, top, *libs, "--emit", "signature"], cwd=work,
                               capture_output=True, text=True, timeout=60)
        if check.returncode:
            return dict(compiled=False, ok=False, error=check.stderr.replace(tmp, ".")[:400])
        try:
            result = scorer.score(exe, task, work, orc=orc, hardware=hardware)
        except (AssertionError, ValueError) as exc:
            return dict(compiled=True, ok=False, error=str(exc).replace(tmp, ".")[:400])
        return dict(compiled=True, ok=True, checks=result)


def assess(exe, folder, job, number, start, queued, *, check=verify):
    begin = monotonic_ns()
    result = check(exe, job["domain"], job["task"], folder / str(number))
    result.pop("checks", None)
    return dict(result, id=job["id"], number=number, received_ns=queued - start,
                begin_ns=begin - start, end_ns=monotonic_ns() - start)


def run(exe, root, *, assignments=None, check=verify):
    jobs = {job["id"]: job for job in (schedule() if assignments is None else assignments)}
    fifo = root / "notify"
    os.mkfifo(fifo, mode=0o600)
    futures = []
    lock = Lock()

    def worker(job_id, number, start, queued):
        result = assess(exe, root / job_id, jobs[job_id], number, start, queued, check=check)
        with lock:
            print(json.dumps(result, ensure_ascii=False), file=log, flush=True)

    with os.fdopen(os.open(fifo, os.O_RDWR), "r") as pipe, (root / "independent.jsonl").open("x") as log, \
            ThreadPoolExecutor(8) as pool:
        print("ready", flush=True)
        for message in pipe:
            if message == "finish\n":
                break
            job_id, number, start = message.split()
            if number not in ("1", "2", "3") or job_id not in jobs:
                raise ValueError("unexpected submission")
            futures.append(pool.submit(worker, job_id, int(number), int(start), monotonic_ns()))
        for result in futures:
            result.result()
    fifo.unlink()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    run(args.compiler.resolve(strict=True), args.root)
