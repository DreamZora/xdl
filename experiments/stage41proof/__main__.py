"""Run queue proofs on the exact direct netlists used for functional replay."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import product
from pathlib import Path
import shutil
from tempfile import mkdtemp

from xumi_tools.project import digest, encoded
from ..stage30c.measure import load, run
from ..stage40b import HERE as OLD, require
from ..stage40b.proof import FAULT, script as bounded
from . import FAULTS, FORMATS, HERE, check_wiring, script, witness_cases
from .hardware import DESIGN

PASS = "SAT proof finished - no model found: SUCCESS!"
FAIL = "SAT proof finished - model found: FAIL!"
WITNESS = "SAT solving finished - model found:"


def counterexample(log, fault):
    frames = {}
    for line in log.splitlines():
        parts = line.split()
        if len(parts) == 5 and parts[0] in ("1", "2") and parts[1].startswith("\\"):
            frames[int(parts[0]), parts[1][1:]] = int(parts[-1], 2)
    require(frames[1, "legal"] == 1 and frames[2, "ok"] == 0, "wrong counterexample")
    if fault == "prefix":
        require(frames[1, "queued"] == 0 and frames[1, "returned"] == 1 and
                frames[2, "queued"] == 1 and frames[2, "active"] == 0 and
                frames[2, "state_ok"] == 0, "wrong invalidation")
        return {"queued": 1, "active": 0}
    a, b, c = frames[1, "dut.q1"], frames[1, "dut.q3"], frames[2, "dut.q2"]
    require(frames[1, "queued"] == 4 and frames[1, "take"] == frames[1, "enter"] == 1 and
            frames[2, "queued"] == 3 and frames[2, "state_ok"] == 1 and
            frames[2, "words_ok"] == 0 and c == a != b, "wrong payload witness")
    return {"q1": a, "q3": b, "next_q2": c}


def execute(work, name, text):
    path = work/(name+".ys")
    path.write_text(text)
    log = run(work, "yosys", "-Q", "-T", "-s", path.name)
    (work/(name+".log")).write_text(log)
    return log, digest(path)


def step(work, fmt, lag, fault=None):
    log, identity = execute(work, "step-"+fmt, script(fmt, lag, fault))
    check_wiring(load(work/("original-"+fmt+".json"))["modules"])
    record = dict(script=identity, netlist=digest(work/("dut."+fmt)))
    if fault:
        require(log.count(FAIL) == 1, "missing SAT counterexample")
        return dict(record, counterexample=counterexample(log, fault))
    require(log.count(PASS) == 4 and log.count(WITNESS) == len(list(witness_cases())),
            f"incomplete legal, flush or coverage checks for {lag} {fmt}")
    return dict(record, proved=log.count(PASS), witnessed=log.count(WITNESS))


def verify_case(root, folder, compiler, lag, fmt, report):
    normal = root/f"{lag}-normal"
    work = folder/f"{lag}-{fmt}"
    work.mkdir()
    for name in ("Dispatch.xum", "Probe.xum"):
        require(digest(normal/name) == report[f"{lag}-normal"]["files"][name], f"wrong {name}")
    require(digest(normal/"Dispatch.xum") == digest(DESIGN), "changed candidate")
    shutil.copyfile(HERE/"step.v", work/"step.v")

    # Repeat the original checks including the selector, separately from the new step harness.
    original = {}
    for claim, mutation in FAULT.items():
        for trigger, broken in (("rst", False), ("cancel", False), ("cancel", True)):
            key = f"{lag}-" + (mutation if broken else "normal")
            filename = "dut."+fmt
            shutil.copyfile(root/key/filename, work/filename)
            require(digest(work/filename) == report[key]["hardware"][fmt]["source"], "untested netlist")
            name = f"{key}-{fmt}-{trigger}-{claim}"
            log, checksum = execute(work, name, bounded(fmt, lag, trigger, claim, broken))
            require((FAIL if broken else PASS) in log, f"incomplete check {name}")
            original[name] = dict(script=checksum, witness=broken)

    shutil.copyfile(normal/("dut."+fmt), work/("dut."+fmt))
    results = {"normal": step(work, fmt, lag)}
    for name, (before, after) in FAULTS.items():
        bad = work/name
        bad.mkdir()
        source = DESIGN.read_text()
        require(source.count(before) == 1, "outdated queue mutation")
        (bad/"Dispatch.xum").write_text(source.replace(before, after))
        shutil.copyfile(normal/"Probe.xum", bad/"Probe.xum")
        shutil.copyfile(work/"step.v", bad/"step.v")
        run(bad, compiler, "Dispatch.xum", "--lib", "Probe.xum", "-P", f"L={lag}",
            "--emit", fmt, "-o", "dut."+fmt)
        results[name] = step(bad, fmt, lag, name)
    return f"{lag}-{fmt}", results, original


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path, help="fresh output directory of experiments.stage41proof.hardware")
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    root = args.root.resolve(strict=True)
    compiler = args.compiler.resolve(strict=True)
    report = load(root/"hardware.json")
    prior = load(HERE/"hardware.json")
    prior["tools"]["xumi"] = digest(compiler)
    yosys = Path(shutil.which("yosys"))
    require(report == prior and report["tools"]["yosys"] == digest(yosys), "recheck hardware first")
    folder = Path(mkdtemp(prefix="proof-", dir=root))
    print(folder, flush=True)

    def task(config):
        lag, fmt = config
        return verify_case(root, folder, compiler, lag, fmt, report["cases"])

    cases, checks = {}, {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        for key, result, full in pool.map(task, product((2, 3), FORMATS)):
            cases[key] = result
            checks.update(full)
            print(key, result["normal"]["proved"], "step proofs and two counterexamples", flush=True)
    require(checks == load(OLD/"proofs.json"), "changed 40b checks")
    require(digest(yosys) == report["tools"]["yosys"] and digest(compiler) == report["tools"]["xumi"],
            "tool changed during proof")
    evidence = dict(cases=cases, checker=digest(HERE/"step.v"), witnesses=list(witness_cases()),
                    prior=digest(OLD/"proofs.json"), yosys=digest(yosys))
    (folder/"proofs.json").write_bytes(encoded(evidence))
    if args.compare:
        require(evidence == load(HERE/"proofs.json"), "changed queue proof")
    print("24 full checks, 12 fault witnesses, 16 transition proofs, 72 covers and 8 queue witnesses")


if __name__ == "__main__":
    main()
