"""Compare resident edit latency. Each arm is validated against fresh V1 processes."""
import argparse
from contextlib import ExitStack
from hashlib import sha256
import json
import os
import re
from pathlib import Path
from shutil import copyfile
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from experiments.legacy_release import ROOT as V1
from xdl_tools.coverage import require
from ..stage33b.__main__ import digest
from ..stage54perf.__main__ import host
from . import EDITS, FORMS, LIB, ORDER, ROOT, STEPS, inputs, request


def line(value):
    return json.dumps(value, separators=(",", ":")).encode() + b"\n"


def members():
    return [LIB.parent / f for f in re.findall(r'from "([^"]+)"', LIB.read_text())]


def manifest():
    files = set(members())
    for task in EDITS:
        for form in FORMS:
            files.update(inputs(task, form))
    return {str(f.relative_to(V1 if f.is_relative_to(V1) else ROOT)): digest(f) for f in sorted(files)}


def base(task, form, folder):
    folder.mkdir()
    top, *extra = inputs(task, form)
    path = folder / top.name
    copyfile(top, path)
    for source in extra:
        if source == LIB:
            (folder / "std").mkdir()
            for f in [source, *members()]:
                copyfile(f, folder / "std" / f.name)
        else:
            copyfile(source, folder / source.name)
    text = path.read_text()
    before, after = EDITS[task]
    require(text.count(before) == 1, f"{task}: invalid edit")
    return path, (text, text.replace(before, after))


def commands(task, form, emit):
    return {point: line(request(task, form, point[0], emit)) for point in STEPS.values()}


def prepare(compiler, folder, task, form, emit):
    top, texts = base(task, form, folder)
    cmd = [compiler, "--session-v1"]
    requests = commands(task, form, emit)
    clean, expected, proof = {}, {}, {}
    for point, payload in requests.items():
        top.write_text(texts[point[1]])
        run = subprocess.run(cmd, input=payload, cwd=folder, capture_output=True, timeout=10)
        require(run.returncode == int(point[0] == 0) and not run.stderr, run.stderr)
        reply = json.loads(run.stdout)
        require(reply["version"] == 1 and reply["ok"] == (point[0] > 0), f"bad cold request {point}")
        if not reply["ok"]:
            require(reply["diagnostic"]["code"] == "E_PARAM", "unexpected failure")
        elif emit:
            require(reply["artifacts"]["sv"].startswith("module "), "empty SystemVerilog")
        clean[point] = reply
    if emit:
        require(len({c["artifacts"]["sv"] for c in clean.values() if c["ok"]}) == 3,
                "parameter or source edit lost")
    top.write_text(texts[0])
    session = subprocess.Popen(cmd, cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE)

    def send(payload):
        start = perf_counter_ns()
        session.stdin.write(payload)
        session.stdin.flush()
        raw = session.stdout.readline()
        return perf_counter_ns() - start, raw

    def measure():
        values = []
        for event, point in STEPS.items():
            if event in ("change", "restore"):
                top.write_text(texts[point[1]])
            elapsed, response = send(requests[point])
            if event in expected:
                require(expected[event] == response, f"{event}: response drift")
            else:
                actual = json.loads(response)
                prior = clean[point]
                extra = {}
                if prior["ok"]:
                    extra = {k: actual[k] for k in ("rebuilt", "reused", "timing_rebound")}
                    require(sorted(extra["rebuilt"] + extra["reused"]) == sorted(prior["rebuilt"]),
                            "missing cached or rebuilt definition")
                    require((event in ("same", "recover")) == (not extra["rebuilt"]), "bad reuse")
                require(actual == dict(prior, **extra), f"{event}: cold / warm mismatch")
                expected[event] = response
                proof[event] = dict(**extra, result=sha256(line(prior)).hexdigest(), bytes=len(response))
            values.append(elapsed)
        return values

    try:
        require(json.loads(send(requests[2, False])[1]) == clean[2, False], "unexpected first response")
        measure()
        return session, measure, proof
    except BaseException:
        session.kill()
        session.wait()
        raise


def summary(timings):
    return {key: dict(zip(STEPS, map(median, zip(*records, strict=True)), strict=True))
            for key, records in timings.items()}


def collect(compiler, root, cpu, rounds):
    record = dict(host=host(cpu), compiler=digest(compiler), sources=manifest(), proof={}, ns={})
    for task in EDITS:
        for mode in ("check", "sv"):
            with ExitStack() as sessions:
                methods = {}
                for form in FORMS:
                    key = f"{task}/{mode}/{form}"
                    proc, call, proof = prepare(compiler, root/key.replace("/", "-"), task, form, mode == "sv")
                    sessions.enter_context(proc)
                    record["proof"][key] = proof
                    record["ns"][key] = []
                    methods[form] = proc, call, key
                for i in range(-6, rounds):
                    for form in ORDER[i % len(ORDER)]:
                        _, call, key = methods[form]
                        row = call()
                        if i >= 0:
                            record["ns"][key].append(row)
                for proc, _, key in methods.values():
                    proc.stdin.close()
                    require(proc.wait(timeout=5) == 1 and not proc.stderr.read()
                            and not proc.stdout.read(), "session failure: " + key)
    require(record["compiler"] == digest(compiler), "compiler changed")
    require(record["sources"] == manifest(), "source changed")
    record["host"]["load_end"] = os.getloadavg()
    record["median_ns"] = summary(record["ns"])
    return record


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", default="target/release/xdl", type=Path)
    cli.add_argument("--rounds", type=int, default=60)
    cli.add_argument("--cpu", type=int, required=True)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    if args.rounds < 6 or args.rounds % 6:
        cli.error("rounds must be a positive multiple of six")
    os.sched_setaffinity(0, {args.cpu})
    with TemporaryDirectory() as work:
        data = collect(args.compiler.resolve(strict=True), Path(work), args.cpu, args.rounds)
    with args.out.open("x") as out:
        print(json.dumps(data, separators=(",", ":")), file=out)
    for key, row in data["median_ns"].items():
        print(key, *(round(n/1000, 1) for n in row.values()))


if __name__ == "__main__":
    main()
