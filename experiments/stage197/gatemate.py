"""Sample the repository-pinned external GateMate flow on an Actions host."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import re
import select
import shutil
import signal
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from experiments.evidence_output import new_report, save_report
from experiments.stage181.check import read, timing_pins
from experiments.stage181.isolate import PACKAGE, ROOT
from .reference import CASES, PACKAGES, SEEDS, VIEWS, commands, inputs, require, schedule, tools
from .summary import check_environment, check_quality, load, rejections, summarize


def save(path, obj):
    save_report(new_report(path), json.dumps(obj, indent=2, allow_nan=False) + "\n")


def output(*argv):
    return subprocess.check_output(argv, text=True, timeout=180).strip()


def environment(xumi, helper):
    gm = Path(os.environ["XUMI_GM_ROOT"]).resolve(strict=True)
    paths = dict(xumi=str(xumi), checkout=str(ROOT), gm=str(gm), helper=str(helper))
    packages = output("dpkg-query", "-W", *PACKAGES)
    build = (ROOT / ".github/targets/build.sh").read_text()
    cpu = next(line.partition(":")[2].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
               if line.startswith("model name"))
    version = subprocess.check_output([tools(paths)["nextpnr"], "--version"],
                                      text=True, stderr=subprocess.STDOUT, timeout=30)
    return dict(execution="external_only", board="not_run", signoff=False, independent_routing=False,
                hold="not_checked", external_io="not_checked", part="CCGM1A1-FBGA324",
                date_utc=datetime.now(timezone.utc).isoformat(), revision=os.environ["GITHUB_SHA"],
                checkout_revision=output("git", "-C", ROOT, "rev-parse", "HEAD"),
                run=os.environ["GITHUB_RUN_ID"], attempt=os.environ["GITHUB_RUN_ATTEMPT"],
                host=platform.platform(), cpu=cpu, cpus=sorted(os.sched_getaffinity(0)),
                paths=paths, sources=(gm / "sources").read_text().splitlines(),
                packages=dict(line.split() for line in packages.splitlines()),
                xumi_version=output(xumi, "--version"), xumi_profile=xumi.parent.name,
                cmake_recipe=re.search(r"-DCMAKE_BUILD_TYPE=(\w+)", build)[1],
                yosys_version=output("/usr/bin/yosys", "-V"), nextpnr_version=version.strip(),
                compiler=output("g++", "--version").splitlines()[0])


def preflight(paths, out):
    """Bind real project inputs, model pins and package lock before timing any tools."""
    lock = out / "task.lock"
    output(paths["xumi"], "extensions", "--extension", PACKAGE, "--write-lock", lock)
    for design in CASES:
        project = ROOT / f"experiments/stage181/{design}.toml"
        args = [paths["xumi"], "physical", "plan", "gatemate.ccgm1a1:route",
                "--extension", PACKAGE, "--locked", lock, "--project", project,
                "--part", "CCGM1A1", "--package", "FBGA324", "--require", "timing",
                "--require", "roundtrip", "--require", "decoded_replay"]
        for key, path in tools(paths).items():
            args.extend(["--tool", f"{key}={path}"])
        for key, path in inputs(paths, design).items():
            args.extend(["--input", f"{key}={path}"])
        for seed in SEEDS:
            plan = json.loads(output(*args, "--param", f"seed={seed}"))
            save(out / f"{design}-{seed}.plan.json", plan)
            require(plan["status"] == "ready" and not plan["missing"] and plan["lock_status"] == "checked"
                    and plan["params"]["seed"] == seed, "incomplete physical plan")
            # Compare command vectors as a multiset: replay moves after image delivery,
            # and the host separately compiles and checks the source RTL.
            planned = Counter((step["program"], *step["args"]) for step in plan["steps"])
            reviewed = Counter(tuple(argv) for name, argv in commands(paths, design, seed).items()
                               if name not in ("compile_design", "replay_design"))
            require(planned == reviewed and all(not step["env"] for step in plan["steps"]),
                    f"review package command changes: {planned - reviewed}; {reviewed - planned}")


def timed(work, name, argv, origin):
    """Linux wait4: charge each command its own CPU time and high-water mark."""
    start = perf_counter_ns()
    with (work / f"{name}.stdout").open("xb") as stdout, (work / f"{name}.stderr").open("xb") as stderr:
        with subprocess.Popen(argv, cwd=work, stdout=stdout, stderr=stderr, start_new_session=True) as proc:
            fd = os.pidfd_open(proc.pid)
            try:
                ready, _, _ = select.select([fd], [], [], 180)
                if not ready:
                    os.killpg(proc.pid, signal.SIGKILL)
                _, status, usage = os.wait4(proc.pid, 0)
                proc.returncode = os.waitstatus_to_exitcode(status)
            finally:
                os.close(fd)
    return dict(name=name, argv=argv, start_ns=start - origin, wall_ns=perf_counter_ns() - start,
                cpu_ns=round((usage.ru_stime + usage.ru_utime) * 1e9), peak_kib=usage.ru_maxrss,
                exit_code=proc.returncode, timeout=not ready)


def quality(work, design):
    mapped = read(work / "mapped.json")["modules"][design]
    routed = read(work / "routed.json")["modules"]["top"]
    settings = routed["settings"]
    require(settings["arch.type"] == "CCGM1A1" and all(int(settings[key], 2) == 1
            for key in ("place", "route")), "device or routing")
    log = (work / "pnr_sta.stderr").read_text()
    require("Using timing mode 'WORST'." in log and "Using performance mode 'SPEED'." in log,
            "unexpected timing corner")
    counts = Counter(cell["type"] for cell in routed["cells"].values())
    restored = read(work / "restore.stdout")
    require(restored["top"] == design and restored["pins"]["clk"] == "X0Y103/GPIO"
            and restored["flip_flops"] == counts["CPE_FF"] and restored["lut_trees"] == counts["CPE_L2T4"],
            "configuration replay")
    image = (work / "image.bit").read_bytes()
    samples = {}
    for view in VIEWS:
        status = (work / f"replay_{view}.stdout").read_text().splitlines()[0]
        require(status == f"PASS samples={CASES[design]['samples']}", (view, status))
        samples[view] = int(status.split("=")[1])
    report = read(work / "report.json")
    (clock, freq), = report["fmax"].items()
    event = "posedge " + clock
    path, = [p for p in report["critical_paths"] if p["from"] == p["to"] == event]
    endpoints = timing_pins(routed, report, event, (work / "route.sdf").read_text())
    return dict(samples=samples, tool_seed=settings["seed"], pins=len(restored["pins"]),
                mapped=Counter(cell["type"] for cell in mapped["cells"].values()), placed=counts,
                clock=clock, target_mhz=freq["constraint"], fmax_mhz=freq["achieved"],
                setup_endpoints=endpoints, critical_ns=sum(item["delay"] for item in path["path"]),
                corner="WORST", mode="SPEED", image_bytes=len(image),
                roundtrip=image == (work / "roundtrip.bit").read_bytes(),
                **{k: restored[k] for k in ("readback", "package", "ram_init_bits", "decoded_fields")})


def missing_endpoint(work):
    """Remove one physical endpoint, including any duplicate appearances on other nets."""
    route = read(work / "routed.json")["modules"]["top"]
    report = read(work / "report.json")
    event = "posedge $iopadmap$clk"
    sdf = (work / "route.sdf").read_text()

    def key(end):
        return end["cell"], end["port"], end["event"]

    nets = report["detailed_net_timings"]
    victim = next(key(end) for net in nets for end in net["endpoints"] if end["event"] == event)
    for net in nets:
        net["endpoints"] = [end for end in net["endpoints"]
                            if end["event"] != event or key(end) != victim]
    try:
        timing_pins(route, report, event, sdf)
    except AssertionError as error:
        require(error.args == (("endpoint mismatch", {victim[:2]}),), str(error))
    else:
        raise AssertionError("accepted missing timing endpoint")
    restored = timing_pins(route, read(work / "report.json"), event, sdf)
    require(restored == CASES["masked_bank"]["setup_endpoints"], "timing recovery")
    return dict(rejected=victim, restored_endpoints=restored)


def sample(work, paths, case):
    work.mkdir()
    design = case["design"]
    recipe = commands(paths, design, case["seed"])
    row = dict(case=case, steps=[])
    start = perf_counter_ns()
    try:
        for name, argv in recipe.items():
            step = timed(work, name, argv, start)
            row["steps"].append(step)
            if step["timeout"] or step["exit_code"] != 0:
                row.update(status="timeout" if step["timeout"] else "tool_failed", stage=name)
                return row
        observed = quality(work, design)
        check_quality(design, observed)
        row.update(quality=observed, status="ok")
    except (OSError, ValueError, AssertionError, LookupError, TypeError) as error:
        row.update(status="check_failed", error=repr(error))
    finally:
        row["elapsed_ns"] = perf_counter_ns() - start
    return row


def collect(out, env):
    cpus = env["cpus"]
    path = new_report(out / "samples.jsonl")
    try:
        with path.open("x", encoding="utf-8") as log:
            for case in schedule(cpus):
                os.sched_setaffinity(0, {case["cpu"]})
                archive = out / "{window}-{trial}-{design}".format(**case)
                with TemporaryDirectory(dir=out.parent) as temp:
                    work = Path(temp) / archive.name
                    row = sample(work, env["paths"], case)
                    print(json.dumps(row, allow_nan=False), file=log, flush=True)
                    print(archive.name, row["status"], row.get("stage", row.get("error", "")), flush=True)
                    shutil.copytree(work, archive, ignore=shutil.ignore_patterns("*.vvp"))
    finally:
        os.sched_setaffinity(0, cpus)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xumi", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    out = args.out.absolute()
    out.mkdir()
    with TemporaryDirectory() as temp:
        helper = Path(temp) / "gmrestore"
        env = environment(args.xumi.resolve(strict=True), helper)
        save(out / "environment.json", env)
        check_environment(env)
        start = perf_counter_ns()
        output("g++", "-std=c++17", "-O2", "-Wall", "-Wextra", PACKAGE / "restore.cpp", "-o", helper)
        built = perf_counter_ns()
        preflight(env["paths"], out)
        save(out / "preparation.json", dict(helper_ns=built - start, plans_ns=perf_counter_ns() - built))
        collect(out, env)
    env, rows = load(out)
    failures = Counter(r["status"] for r in rows)
    save(out / "attempts.json", failures)
    require(failures["ok"] == len(rows), f"external reference failures: {failures}")
    faults = rejections(env, rows)
    faults["deleted_endpoint"] = missing_endpoint(out / "1-1-masked_bank")
    save(out / "rejected.json", faults)
    save(out / "summary.json", summarize(env, rows))


if __name__ == "__main__":
    main()
