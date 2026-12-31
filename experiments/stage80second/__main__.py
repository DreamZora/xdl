"""Replay original, single and combined substitutions on the two public designs."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text
from ..stage7a.runner import check_hierarchy, invoke, success
from ..stage22.hardware import FORMATS, replay
from ..stage22.project import refusal
from ..stage46b.runner import MEMBERS, simulate
from ..stage78lang.replay import digest, fingerprint, require
from ..stage80select.__main__ import identify, tools
from ..stage80select.checked import LIBRARY
from . import ARMS, CORDIC_SHIFT, cases, faults, hierarchy, source


def prepare(work, compiler, case, arm):
    cmd = [str(compiler), case.name+".xdl"]
    (work/cmd[1]).write_text(source(case.name, arm))
    if case.name == "Cordic":
        shutil.copyfile(CORDIC_SHIFT, work/CORDIC_SHIFT.name)
        cmd.extend(["--lib", CORDIC_SHIFT.name])
    if arm != "explicit":
        for name in ("coding", *MEMBERS):
            path = Path("stdlib/std")/(name+".xdl")
            (work/path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(compiler.parent/path, work/path)
        cmd.extend(["--library-root", "stdlib"])
    if arm.startswith("dual-"):
        shutil.copytree(LIBRARY/"checked", work/"trial/checked")
        shutil.copyfile(LIBRARY/"dual/IndexValid.xdl", work/"trial/checked/IndexValid.xdl")
        cmd.extend(["--library-root", "trial"])
    (work/"vectors.jsonl").write_text(vectors_text(case))
    return cmd


def audit(work, cmd, graph, meta):
    data = json.loads(success(invoke(work, cmd, "--emit", "ir")))
    top = meta["top"]
    units = data.get("definitions", {top: data})
    check_hierarchy(units, graph)
    check_hierarchy(meta["definitions"], graph)
    files = {str(p.relative_to(work)): digest(p) for p in work.rglob("*.xdl")}
    require(meta["sources"] == files, "source drift")
    for symbol, unit in units.items():
        module = unit["module"]
        spec = "".join(f"${key}${value}" for key, value in unit["parameters"].items())
        path = module.replace("checked$select$$", "trial/checked/").replace("std$coding$$", "stdlib/std/")
        require(symbol == module+spec and unit["source"] == path+".xdl", (symbol, unit["source"]))
    paths = {}
    def visit(path, symbol):
        paths[path] = symbol
        for key, child in graph[symbol].items():
            visit(path+"."+key, child)
    visit(top, top)
    require(meta["paths"] == paths, paths)
    widths = {s: max(n["width"] for n in unit["nodes"]) for s, unit in units.items()}
    return dict(source=files[cmd[1]], files=fingerprint(files), widths=widths,
                max_width=max(widths.values()), instances=len(paths)-1)


def run(work, cmd, orc, case, arm, pool, fault=None):
    netmap = success(invoke(work, cmd, "--emit", "netmap"))
    meta = json.loads(netmap)
    graph = hierarchy(case.name, arm)
    result = audit(work, cmd, graph, meta)
    result["netmap"] = sha256(netmap.encode()).hexdigest()
    if not fault:
        (work/"original.json").write_text(netmap)
    result["engines"] = {
        key: simulate(work, [str(exe), *cmd[1:]], case, key, fault)
        for key, exe in (("interpreter", cmd[0]), ("orc", orc))}
    result["outputs"] = {t: meta["outputs"][t]["sha256"] for t in FORMATS}

    def check(target):
        text = success(invoke(work, cmd, "--emit", target))
        require(sha256(text.encode()).hexdigest() == result["outputs"][target], target)
        folder = work/target
        folder.mkdir(exist_ok=True)
        if pool:
            return replay(folder, case, graph, target, text, fault, case.state_bits)

    if pool:
        result["cost"] = dict(zip(FORMATS, pool.map(check, FORMATS), strict=True))
    else:
        for target in FORMATS:
            check(target)
    return result


def compare(work, compiler, orc, case, arm, pool):
    cmd = prepare(work, compiler, case, arm)
    path = work/cmd[1]
    text = path.read_text()
    verify = [*cmd, "--verify-map", "original.json"]
    good = run(work, cmd, orc, case, arm, pool)
    success(invoke(work, verify))
    negative = {}
    for label, (old, new, diff) in faults(case.name, arm):
        path.write_text(edit(text, old, new))
        message = refusal(work, verify, "E_STALE_MAP", cmd[1])
        bad = run(work, cmd, orc, case, arm, pool, diff)
        require(all(bad["outputs"][t] != good["outputs"][t] for t in FORMATS), label)
        path.write_text(text)
        success(invoke(work, verify))
        recovered = run(work, cmd, orc, case, arm, pool)
        require(recovered == good, (arm, label, "recovery failed"))
        negative[label] = dict(stale=message, difference=diff, faulty=bad, recovery=fingerprint(recovered))
    return dict(baseline=good, faults=negative)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("compiler", "orc", "out"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--quick", action="store_true", help="skip synthesis and hardware replay")
    args = parser.parse_args()
    compiler, orc = (p.resolve(strict=True) for p in (args.compiler, args.orc))
    report = dict(identity=identify(compiler, orc), projects={})
    if not args.quick:
        report["tools"] = tools()
    with ThreadPoolExecutor(args.jobs) as pool:
        for case, info in cases():
            vectors = sha256(vectors_text(case).encode()).hexdigest()
            entry = dict(samples=len(case.vectors), vectors=vectors, coverage=info, arms={})
            for arm in ARMS:
                with TemporaryDirectory(prefix="xdl-select-") as tmp:
                    entry["arms"][arm] = compare(Path(tmp), compiler, orc, case, arm,
                                                  None if args.quick else pool)
                print(case.name, arm, flush=True)
            report["projects"][case.name] = entry
    require(report["identity"] == identify(compiler, orc), "RC2 drift")
    args.out.write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")


if __name__ == "__main__":
    main()
