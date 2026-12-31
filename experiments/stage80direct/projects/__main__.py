"""Replay the direct library and verify restoration of the prior source and output maps."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from ...evidence_output import new_report, save_report
from ...stage7a.runner import invoke, success
from ...stage22.hardware import FORMATS, replay
from ...stage22.project import refusal
from ...stage46b.runner import MEMBERS, simulate
from ...stage78lang.replay import digest, fingerprint, require
from ...stage80second import cases
from ...stage80second.__main__ import audit, prepare as install_rc2
from ...stage80select.__main__ import identify, tools
from .. import ORIGINAL, prepare_snapshot
from . import ARMS, graph, second_input


def project(work, compiler, orc, root, case, arm, reference):
    work.mkdir()
    cmd = install_rc2(work, compiler, case, arm)
    prior = reference["arms"][arm]["baseline"]
    require(digest(work/cmd[1]) == prior["source"] and digest(work/"vectors.jsonl") == reference["vectors"],
            "original fixture changed")

    def emit(fmt):
        return success(invoke(work, cmd, "--emit", fmt))

    old = work/"rc2.json"
    old.write_text(emit("netmap"))
    require(digest(old) == prior["netmap"], "RC2 netmap drift")
    success(invoke(work, cmd, "--verify-map", old.name))
    (work/"stdlib").rename(work.parent/"saved")
    (work/"stdlib/std").mkdir(parents=True)
    for name in ("coding", *MEMBERS, "XIndexValid"):
        file = Path("std")/(name+".xdl")
        shutil.copyfile(root/file, work/"stdlib"/file)
    upgrade = refusal(work, [*cmd, "--verify-map", old.name], "E_STALE_MAP", "stdlib/std/")
    new = work/"direct.json"
    new.write_text(emit("netmap"))
    meta = json.loads(new.read_bytes())
    expected = graph(case.name, arm)
    info = audit(work, cmd, expected, meta)
    require(info["source"] == prior["source"] and info["max_width"] == prior["max_width"], arm)
    success(invoke(work, cmd, "--verify-map", new.name))
    engines = {key: simulate(work, [str(exe), *cmd[1:]], case, key, None)
               for key, exe in (("interpreter", compiler), ("orc", orc))}
    outputs, cost = {}, {}
    for fmt in FORMATS:
        text = emit(fmt)
        outputs[fmt] = sha256(text.encode()).hexdigest()
        require(outputs[fmt] == meta["outputs"][fmt]["sha256"] != prior["outputs"][fmt], fmt)
        cost[fmt] = replay(work, case, expected, fmt, text, None, case.state_bits)

    (work/"stdlib").rename(work.parent/"used")
    (work.parent/"saved").rename(work/"stdlib")
    rollback = refusal(work, [*cmd, "--verify-map", new.name], "E_STALE_MAP", "stdlib/std/")
    success(invoke(work, cmd, "--verify-map", old.name))
    restored = {fmt: sha256(emit(fmt).encode()).hexdigest() for fmt in FORMATS}
    require(emit("netmap") == old.read_text() and restored == prior["outputs"], "RC2 rollback failed")
    return dict(**info, netmap=digest(new), engines=engines, outputs=outputs, cost=cost,
                upgrade=upgrade, rollback=rollback, restored=digest(old), rc2_outputs=restored)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("compiler", "orc"):
        parser.add_argument("--"+arg, type=Path, required=True)
    parser.add_argument("--out", type=new_report, required=True)
    parser.add_argument("--jobs", type=int, default=1)
    args = parser.parse_args()
    compiler, orc = (p.resolve(strict=True) for p in (args.compiler, args.orc))
    previous = second_input("results.json")
    baseline = json.loads(previous)
    report = dict(identity=identify(compiler, orc), tools=tools(),
                  previous=sha256(previous).hexdigest(), projects={})
    for key in ("identity", "tools"):
        require(report[key] == baseline[key], key)
    with TemporaryDirectory() as tmp:
        root = Path(tmp)/"candidate"
        report["library"] = fingerprint(prepare_snapshot(ORIGINAL, root))

        def execute(job):
            case, arm = job
            with TemporaryDirectory() as folder:
                result = project(Path(folder)/"work", compiler, orc, root, case, arm,
                                 baseline["projects"][case.name])
            print(case.name, arm, flush=True)
            return result

        jobs = [(case, arm) for case, _ in cases() for arm in ARMS]
        with ThreadPoolExecutor(args.jobs) as pool:
            for (case, arm), result in zip(jobs, pool.map(execute, jobs), strict=True):
                row = report["projects"].setdefault(case.name, dict(
                    samples=len(case.vectors), vectors=baseline["projects"][case.name]["vectors"], arms={}))
                row["arms"][arm] = result
    require(report["identity"] == identify(compiler, orc), "RC2 drift")
    save_report(args.out, json.dumps(report, sort_keys=True, indent=2)+"\n")


if __name__ == "__main__":
    main()
