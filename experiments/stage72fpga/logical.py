"""Rebuild firmware, retain audited snapshots and measure first checked outputs."""
import argparse
from hashlib import sha256
from itertools import islice
import json
from pathlib import Path
import shutil
import subprocess
from time import perf_counter_ns

from ..r8 import firmware, generate, peripheral
from ..r8.__main__ import run as system_run
from ..r8.firmware.check import execute
from . import R8, digest, load, require, save, size, timed


def quick(compiler, work):
    rom = firmware.build(work / "fw")
    scenarios = {}
    for fault, expected in (("", 1), ("copy", 4), ("tail", 5), ("guard", 6), ("irq", 7), ("gpio", 8)):
        result = execute(rom, fault=fault)
        require(result["signature"] == expected and result["result"] == (2 if fault else 1)
                and result["tx"] == ("" if fault else "52380a"), f"firmware {fault}")
        scenarios[fault or "success"] = result
    project = work / "control"
    generate.materialize(project, debug=True)
    control = peripheral.check(compiler, project)
    require(control == load(R8 / "results.json")["control"], "changed control handshake")
    assets = {f.name: digest(f) for f in (work / "fw").iterdir()}
    images = load(project / "project.json")["images"]
    require((project / images["CODE"]["path"]).read_bytes() == (firmware.HERE / "boot.hex").read_bytes(),
            "different generated CODE")
    return dict(compiler=digest(compiler), control=control, firmware=scenarios, assets=assets,
                images=images, code=sha256(rom).hexdigest(), data=sha256(firmware.data()).hexdigest())


def edits(work, compiler):
    """Issue one batch ending at the first cache-dependent output, after preparing files."""
    cases = {mode: work / mode for mode in ("handoff", "off")}
    with (cases["handoff"] / "events.jsonl").open() as a, (cases["off"] / "events.jsonl").open() as b:
        count = next(i for i, (left, right) in enumerate(zip(a, b), 1) if left != right)
    require(1 < count < 24257, "missing observable cache change")
    reports = []
    hot = work / "hot"
    hot.mkdir()
    with subprocess.Popen([compiler, "--session-v1"], cwd=hot, text=True, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as proc:
        for mode in ("handoff", "off", "handoff"):
            src = cases[mode]
            manifest = load(src / "project.json")
            images = {k: v["path"] for k, v in manifest["images"].items()}
            for path in [*manifest["sources"], *images.values()]:
                shutil.copyfile(src / path, hot / path)
            with (src / "events.jsonl").open() as stream:
                lines = list(islice(stream, count))
            (hot / "prefix.jsonl").write_text("".join(lines))
            request = dict(version=1, top="R8Top.xum", libs=[f+".xum" for f in manifest["libraries"]],
                           images=images, events="prefix.jsonl")
            text = json.dumps(request) + "\n"
            start = perf_counter_ns()
            proc.stdin.write(text)
            proc.stdin.flush()
            answer = json.loads(proc.stdout.readline())
            save_name = hot / f"{len(reports)}-{mode}.json"
            require(answer["ok"] and not answer["plan_reused"], f"stale {mode} plan")
            trace = answer["trace"]
            require(trace[-1] == dict(engine="interpreter", status="ok", events=count, checked=count)
                    and len(trace) == count+1 and trace[-2]["after"] == json.loads(lines[-1])["expect"],
                    f"wrong {mode} prefix")
            elapsed = perf_counter_ns()-start
            save(save_name, dict(request=request, answer=answer))
            reports.append(dict(mode=mode, events=count, elapsed_ns=elapsed, rebuilt=answer["rebuilt"],
                                changed_sample=trace[-2]["after"]))
        proc.stdin.close()
        require(proc.wait(timeout=30) == 0, "session failed")
    first, other, last = [r.pop("changed_sample") for r in reports]
    require(first == last and first != other, "cache change or recovery not visible")
    return dict(requests=reports, differing_pins=sorted(k for k in first if first[k] != other[k]))


def full(compiler, work):
    reference = load(R8 / "results.json")
    del reference["engines"]["orc"]  # Separate optional binary, outside this package.
    actual = system_run(compiler, None, work)
    save(work / "r8.json", actual)
    require(load(work / "r8.json") == reference, "different R8 system or warm edit")
    costs = {}
    for mode, n in (("handoff", 24257), ("off", 24257), ("paused", 24261)):
        path = work / mode
        project = load(path / "project.json")
        command = [compiler, *project["args"]]
        cold = timed(path, "cold", [*command, "--emit", "map", "-o", "cold.map"], cwd=path)
        mapping = load(path / "cold.map")
        require(mapping["images"] == {k: v["sha256"] for k, v in project["images"].items()}
                and mapping["sources"] == project["sources"], "wrong project in cold build")
        cost = timed(path, "checked", [*command, "--events", "events.jsonl"], cwd=path)
        lines = (path / "checked.stdout").read_bytes().splitlines()
        require(len(lines) == n+1 and json.loads(lines[-1]) ==
                dict(status="ok", engine="interpreter", checked=n, events=n), f"short replay {mode}")
        costs[mode] = dict(expanded=size(mapping), cold_map=cold, checked=cost,
                           events=n, events_s=round(n*1e9/cost["elapsed_ns"]),
                           stimulus=digest(path / "events.jsonl"), output=digest(path / "checked.stdout"))
    return dict(compiler=digest(compiler), measurements=costs, edits=edits(work, compiler))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--quick", action="store_true")
    args = cli.parse_args()
    args.out.mkdir(parents=True)
    program = args.compiler.resolve(strict=True)
    result = (quick if args.quick else full)(program, args.out.resolve())
    save(args.out / "results.json", result)


if __name__ == "__main__":
    main()
