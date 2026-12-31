"""Compare checked narrow and wide MAC replay on a pinned Linux CPU."""
import argparse
import csv
import json
import os
from pathlib import Path
import platform
from random import Random
from shutil import copyfile
from statistics import median
import subprocess
from tempfile import TemporaryDirectory

from ..stage7d.engine_errors import complete, lines, observations
from ..stage72 import require
from ..stage74 import encoded
from ..stage141ram.measure import sample

HERE = Path(__file__).resolve().parent
TOP = "accumulate.xum"
ROUNDS = 12
CASES = ((64, "sim"), (64, "events"), (512, "sim"), (512, "events"), (2048, "sim"))


def vectors(width, mode):
    rng = Random(143)
    mask = (1 << width) - 1
    total = None
    for i in range(256 if width == 2048 else 1024):
        # Back-to-back maximal products force carry out of the high limb.
        x, y = (mask, mask) if i in (1, 2) else (rng.getrandbits(width), rng.getrandbits(width))
        pins = dict(take=int(i % 7 != 4), rst=int(i % 251 == 0), x=x, y=y)
        previous = dict(sum=total)
        if pins["rst"]:
            total = 0
        elif pins["take"]:
            total = (total + x * y) % (1 << (2 * width))
        if mode == "events":
            yield dict(inputs=pins | dict(clk=0), expect=previous)
            yield dict(inputs=pins | dict(clk=1), expect=dict(sum=total))
        else:
            row = dict(inputs=pins, expect=dict(sum=total))
            if i:
                row["before"] = previous
            yield row


def fixtures(root, width, mode):
    rows = list(vectors(width, mode))
    name = f"{mode}-{width}.jsonl"
    (root / name).write_bytes(lines(rows))
    params = dict(W=width)
    if mode == "sim":
        spec = dict(sources=[TOP], params=params)
        (root / f"{width}.json").write_bytes(encoded(spec))
    jobs = {}
    for engine in ("orc", "interpreter"):
        args = [TOP, "-P", f"W={width}", "--engine", engine, "--" + mode, name, "--batch-size", "257"]
        trace = complete(observations(rows, mode), engine, mode)
        jobs[engine, "cli"] = args, trace
        request = encoded(dict(version=1, engine=engine, top=TOP, params=params) | {mode: name})
        for phase in ("first", "hot"):
            hit = phase == "hot"
            fields = dict(version=1, top="accumulate", ok=True, artifacts={}, timing_rebound=not hit,
                          plan_reused=hit, reused=["accumulate"] if hit else [],
                          rebuilt=[] if hit else ["accumulate"])
            want = encoded(fields)[:-2] + b',"trace":[' + trace[:-1].replace(b"\n", b",") + b']}\n'
            jobs[engine, phase] = request, want
    return jobs


def probe(root, exe, width, engine, jobs, build):
    run = subprocess.run([exe, f"{width}.json", f"sim-{width}.jsonl", engine, "2"],
                         cwd=root, timeout=60, capture_output=True, check=True)
    d = json.loads(run.stderr)
    require(run.stdout == jobs[engine, "cli"][1] * 2, (width, engine))
    first, hot = d["runs"]
    require(d["engine"] == engine and not d["instrumented"] and
            not first["reused"] and hot["reused"], d)
    if build == "new":
        require((d["object_bytes"] > 0) == (engine == "orc"), d)
    return dict(llvm=d["llvm"], prepare=d["prepare_ns"], init=first["init_ns"],
                lower=d["lower_ns"], parse=d["parse_ns"], optimize=d["optimize_ns"],
                compile=d["compile_ns"], kernel=hot["kernel_ns"], convert=hot["convert_ns"],
                object_bytes=d.get("object_bytes"))


def preflight(root, old, cases):
    for (width, mode), jobs in cases.items():
        sample(root, old, "interpreter", jobs)
        if width == 64:
            sample(root, old, "orc", jobs)
        else:
            args, _ = jobs["orc", "cli"]
            run = subprocess.run([old, *args], cwd=root, timeout=60, capture_output=True)
            require(run.returncode == 1 and not run.stdout and b"E_TARGET" in run.stderr
                    and f"got {width} bits".encode() in run.stderr, run.stderr[:240])
        print(width, mode, "old: checked" if width == 64 else "old ORC: E_TARGET")


def collect(root, cases, old, old_probe, new, binary, cpus):
    for window, cpu in enumerate(cpus):
        os.sched_setaffinity(0, {cpu})
        for i in range(ROUNDS):
            # Rotate which executable goes first, and reverse pairs of triplets.
            for width, mode in cases if window == 0 else reversed(cases):
                jobs = cases[width, mode]
                users = ["baseline", "new", "repeat"] if width == 64 else ["new"]
                users = users[i % len(users):] + users[:i % len(users)]
                if (window + i // len(users)) % 2:
                    users.reverse()
                engines = ["orc", "interpreter"]
                if (window + i) % 2:
                    engines.reverse()
                for engine in engines:
                    for build in users:
                        data = sample(root, new if build == "new" else old, engine, jobs)
                        yield dict(cpu=cpu, width=width, mode=mode, engine=engine, build=build,
                                   round=i + 1, cli=data["cli"]["wall"], first=data["first"]["wall"],
                                   hot=data["hot"]["wall"], cli_cpu=data["cli"]["cpu"],
                                   first_cpu=data["first"]["cpu"], hot_cpu=data["hot"]["cpu"],
                                   hot_wait=data["hot"]["wait"], peak_kib=data["peak_kib"])
                        if mode == "sim":
                            exe = binary if build == "new" else old_probe
                            measured = probe(root, exe, width, engine, jobs, build)
                            yield dict(cpu=cpu, width=width, mode="probe", engine=engine,
                                       build=build, round=i + 1, **measured)


def report(records):
    for cpu in sorted({r["cpu"] for r in records}):
        for width, mode in CASES + tuple((w, "probe") for w, m in CASES if m == "sim"):
            for engine in ("interpreter", "orc"):
                group = [r for r in records if (r["cpu"], r["width"], r["mode"], r["engine"]) ==
                         (cpu, width, mode, engine)]
                series = {build: [r for r in group if r["build"] == build]
                          for build in ("new", "baseline", "repeat")}
                new = series["new"]
                fields = ("init", "prepare", "kernel", "convert") if mode == "probe" else ("cli", "first", "hot")
                print(cpu, width, mode, engine, *(f"{field}={median(r[field] for r in new)/1e6:.4f}"
                      for field in fields), "bytes" if mode == "probe" else "KiB",
                      median(r["object_bytes" if mode == "probe" else "peak_kib"] for r in new))
                if series["baseline"]:
                    ratios = []
                    triplets = list(zip(new, series["baseline"], series["repeat"], strict=True))
                    metrics = ("init", "kernel") if mode == "probe" else fields + ("peak_kib",)
                    for key in metrics:
                        dr = median(n[key] / (x[key] * y[key])**0.5 for n, x, y in triplets)
                        noise = median(y[key] / x[key] for _, x, y in triplets)
                        ratios.append(f"{key}={100*(dr-1):+.2f}/{100*(noise-1):+.2f}%")
                    print("   paired vs repeat", *ratios)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("--run", nargs=4, type=Path,
                        metavar=("OLD_PROBE", "XUMI", "PROBE", "CSV"))
    args = parser.parse_args()
    old = args.baseline.resolve(strict=True)
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        copyfile(HERE / TOP, root / TOP)
        cases = {(w, m): fixtures(root, w, m) for w, m in CASES}
        preflight(root, old, cases)
        if not args.run:
            return
        prior, new, binary, out = args.run
        cpus = sorted(os.sched_getaffinity(0))
        require(len(cpus) == 2, "select two separate cores via taskset -c")
        print(platform.release(), platform.python_version(), "binary sizes:", old.stat().st_size,
              new.stat().st_size)
        data = list(collect(root, cases, old, prior.resolve(strict=True), new.resolve(strict=True),
                            binary.resolve(strict=True), cpus))
    with out.open("x") as fp:
        fields = list(dict.fromkeys(k for row in data for k in row))
        writer = csv.DictWriter(fp, fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(data)
    report(data)


if __name__ == "__main__":
    main()
