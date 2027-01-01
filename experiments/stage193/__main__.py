"""Compare isolated full deliveries with edits to a resident implementation."""
import argparse
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import platform
import random
import select
import shutil
from statistics import median
import subprocess
from tempfile import TemporaryDirectory, TemporaryFile
from time import perf_counter_ns

from experiments.evidence_output import new_report, save_report
from experiments.stage133bind.sandbox import libs
from experiments.stage186.benchmark import cases
from experiments.stage186.benchmark.cases import SEEDS, require
from experiments.stage186.benchmark.summary import stats

PARTS = {"ice40": "hx8k", "gatemate": "ccgm1a1"}
TIMER = Path("/usr/bin/time")
TIMEOUT = 240


def save(path, data):
    save_report(new_report(path), json.dumps(data, indent=2) + "\n")


def version(*args):
    return subprocess.check_output(args, text=True).strip()


@contextmanager
def process(command, resource_path, log, name):
    """Keep GNU time inside bwrap so it accounts for xumi, not the launcher."""
    row = dict(process=name)
    with TemporaryFile() as errors:
        start = perf_counter_ns()
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=errors, bufsize=0) as child:
            try:
                yield child, start
                child.stdin.close()
                row["exit"] = child.wait(timeout=TIMEOUT)
                user, system, peak, status = resource_path.read_text().split()
                row.update(user_s=float(user), system_s=float(system), peak_kib=int(peak))
                require(row["exit"] == int(status) == 0 and row["peak_kib"] > 0, row)
            except Exception as exc:
                if child.poll() is None:
                    child.kill()
                    child.wait()
                errors.seek(0)
                row.update(failure=str(exc), stderr=errors.read()[-2048:].decode(errors="replace"))
                raise
            finally:
                print(json.dumps(row), file=log, flush=True)


def reply(child, start):
    output = bytearray()
    while not output.endswith(b"\n"):
        remaining = TIMEOUT - (perf_counter_ns() - start) / 1e9
        if remaining <= 0 or not select.select([child.stdout], [], [], remaining)[0]:
            raise TimeoutError("implementation reply timeout")
        chunk = os.read(child.stdout.fileno(), 65536)
        require(chunk, "missing implementation reply")
        output.extend(chunk)
    return bytes(output)


def inspect(chip, receipt, source, products, part, row):
    require(json.loads(receipt).get("status") == "ok", receipt[:2048])
    report = cases.inspect(chip, receipt, source, "truth_edit", row["seed"])
    truth = [0, 1, 1, 0] if row["logic"] == "xor" else [0, 0, 0, 1]
    cells = json.loads((chip / "circuit.json").read_bytes())["cells"]
    lut, = [cell for cell in cells if cell["kind"] == "lut"]
    require(lut["params"] == truth * (4 if part == "hx8k" else 1), lut)
    require(report["resources"] == {"input": 2, "output": 1, "lut": 1}, report["resources"])
    if row["arm"] == "B":
        edit = report["incremental"]
        expected = "rebuild" if row["phase"] == "initial" else "reuse"
        require(edit["action"] == expected, edit)
        if expected == "reuse":
            require(edit["reused_edges"] == report["switches"] > 0, edit)
            require(edit["device_index_reused"] == (row["phase"] != "resume"), edit)
        row["incremental"] = edit
    reference = products / str(row["seed"]) / row["logic"]
    if not reference.exists():
        shutil.copytree(chip, reference)
    else:
        cases.compare(reference, chip, report)
    row.update(image_bytes=report["image_bytes"], switches=report["switches"])


def run_seed(programs, args, work, source, part, window, seed, log, costs):
    rows = []
    products = args.out / "products"
    prefix = f"w{window}-s{seed}"
    checkpoint = args.out / f"{prefix}.json"

    def launch(arm, name, argv, mounts=()):
        folder = work / arm
        usage = folder / f"{name}.time"
        cmd = [*programs[arm], "--bind", folder, "/out", *mounts,
               "/time", "-f", "%U %S %M %x", "-o", f"/out/{usage.name}",
               "/xumi", "implement", *argv]
        return process(cmd, usage, costs, name)

    def run(phase, i, arm, position, resident=None):
        logic = "and" if i % 2 else "xor"
        label = f"{prefix}-{arm}-{phase}-{i}"
        name = f"{prefix}-session" if resident else label
        row = dict(process=name, phase=phase, index=i, arm=arm, position=position,
                   window=window, seed=seed, logic=logic)
        chip = work / arm / label
        argv = [f"{logic}_gate.xum", "--pins", "pins.json", "--seed", str(seed),
                "--out", f"/out/{label}"]
        try:
            if resident:
                if phase == "checkpoint":
                    argv += ["--checkpoint"]
                child, opened = resident
                request = (json.dumps(argv) + "\n").encode()
                start = opened if phase == "initial" else perf_counter_ns()
                child.stdin.write(request)
                response = reply(child, start)
                row["wall_ns"] = perf_counter_ns() - start
            else:
                mounts = []
                if phase == "resume":
                    mounts = ["--ro-bind", checkpoint, "/moved.json"]
                    argv += ["--resume", "/moved.json"]
                with launch(arm, name, [*argv, "--device-data", "/data"], mounts) as (child, start):
                    response = reply(child, start)
                    row["wall_ns"] = perf_counter_ns() - start
            inspect(chip, response, source, products, part, row)
            if phase == "checkpoint":
                shutil.copyfile(chip / "checkpoint.json", checkpoint)
                row["checkpoint_bytes"] = checkpoint.stat().st_size
            shutil.rmtree(chip)
        except Exception as exc:
            row["failure"] = str(exc)
            raise
        finally:
            print(json.dumps(row), file=log, flush=True)
        rows.append(row)

    for pos, arm in enumerate("AR" if window == 0 else "RA"):
        run("initial", 0, arm, pos)
    with launch("B", f"{prefix}-session", ["--session", "--device-data", "/data"]) as session:
        run("initial", 0, "B", 2, session)
        run("repeat", 0, "B", 0, session)
        run("checkpoint", 0, "B", 0, session)
        for i in range(1, (3 if args.screen_only else 34) + 1):
            order = "ARB" if (window + i) % 2 else "RAB"
            rotate = (i + window + SEEDS.index(seed)) % 3
            for position, arm in enumerate(order[rotate:] + order[:rotate]):
                run("edit", i, arm, position, session if arm == "B" else None)
    run("resume", 1, "B", 0)
    return rows


def summarize(groups):
    def wall(group, phase, i=0, arm="B"):
        result, = [r["wall_ns"] for r in group if (r["phase"], r["index"], r["arm"])
                   == (phase, i, arm)]
        return result

    def baseline(group, phase, i=0):
        return math.sqrt(wall(group, phase, i, "A") * wall(group, phase, i, "R"))

    warm, full, savings, noise, setup = [], [], [], [], []
    for group in groups:
        cost = wall(group, "initial") + wall(group, "checkpoint") - baseline(group, "initial")
        totals = [cost]
        local = []
        for i in range(1, max(r["index"] for r in group) + 1):
            b = wall(group, "edit", i)
            ref = baseline(group, "edit", i)
            warm.append(b)
            full.append(ref)
            local.append(1 - b / ref)
            totals.append(totals[-1] + b - ref)
            noise.append(abs(math.log(wall(group, "edit", i, "A") / wall(group, "edit", i, "R"))))
        savings.append(local)
        setup.append(dict(seed=group[0]["seed"], full_first_ns=baseline(group, "initial"),
                          first_ns=wall(group, "initial"), repeat_ns=wall(group, "repeat"),
                          checkpoint_ns=wall(group, "checkpoint"), resume_ns=wall(group, "resume", 1),
                          cumulative_extra_ns=totals,
                          break_even_edits=next((i for i in range(len(totals))
                                                 if max(totals[i:]) <= 0), None)))

    # Resample edit batches with all three seed observations kept together.
    batches = list(zip(*savings, strict=True))
    draw = random.Random(193)
    boot = sorted(median(v for batch in draw.choices(batches, k=len(batches)) for v in batch)
                  for _ in range(10000))
    interval = [boot[249], boot[9749]]
    gain = median(1 - b / a for a, b in zip(full, warm, strict=True))
    eta = math.exp(median(noise)) - 1
    passes = gain > max(.05, eta) and interval[0] > 0 and stats(warm)["p95"] <= stats(full)["p95"]
    return dict(setup=setup, pairs=len(full), full_ns=stats(full), resident_ns=stats(warm),
                saving=gain, noise=eta, ci95=interval, edit_screen=passes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xumi", type=Path)
    parser.add_argument("family", choices=PARTS)
    parser.add_argument("data", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--screen-only", action="store_true")
    args = parser.parse_args()
    args.out.mkdir()
    args.out = args.out.resolve()
    part = PARTS[args.family]
    package = cases.PARTS[args.family][part]
    data = (args.data / f"{part}-{package}").resolve(strict=True)
    inputs = args.out / "inputs"
    cases.stage(inputs, part, package, cases.LUT)
    xor = (inputs / "xor_gate.xum").read_text()
    require(xor.count("^") == 1, xor)
    (inputs / "and_gate.xum").write_text(xor.replace("^", "&"))
    cpus = sorted(os.sched_getaffinity(0))
    require(len(cpus) > 1, "two CPU windows required")
    windows = [cpus[0], cpus[-1]]
    save(args.out / "environment.json",
         dict(revision=version("git", "rev-parse", "HEAD"), compiler=version(args.xumi, "--version"),
              part=part, package=package, seeds=SEEDS, windows=windows, screen_only=args.screen_only,
              platform=platform.platform(), python=platform.python_version(), rustc=version("rustc", "-Vv"),
              bwrap=version("bwrap", "--version"), timer=version(TIMER, "--version"),
              data_sources=(args.data / "SOURCES").read_text(), independent_readback="not_run"))
    summaries = []
    with TemporaryDirectory() as temp, new_report(args.out / "rows.jsonl").open("x") as log, \
            new_report(args.out / "processes.jsonl").open("x") as costs:
        work = Path(temp).resolve()
        programs = {}
        for arm in "ARB":
            (work / arm).mkdir()
            exe = shutil.copy(args.xumi, work / f"program-{arm}")
            programs[arm] = ["bwrap", "--die-with-parent", "--unshare-all", "--clearenv",
                             "--tmpfs", "/tmp", "--ro-bind", exe, "/xumi",
                             "--ro-bind", TIMER, "/time", *libs([exe, TIMER]),
                             "--ro-bind", inputs, "/input", "--chdir", "/input",
                             "--ro-bind", data, "/data"]
        for window, cpu in enumerate(windows):
            os.sched_setaffinity(0, {cpu})
            batches = []
            for seed in SEEDS:
                print(part, "window", window, "seed", seed, flush=True)
                batches.append(run_seed(programs, args, work, inputs, part, window, seed, log, costs))
            summaries.append(summarize(batches))
    save(args.out / "summary.json", dict(part=part, windows=summaries,
                                        screen_only=args.screen_only))


if __name__ == "__main__":
    main()
