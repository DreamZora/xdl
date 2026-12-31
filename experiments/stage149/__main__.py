"""Replay a freshly selected implementation without the source tree or host runtimes."""
import argparse
import json
from pathlib import Path
from shutil import copy
from tempfile import TemporaryDirectory

from experiments.stage138.public.__main__ import isolated
from experiments.stage7a.runner import invoke, success
from experiments.stage36a.oracle import require
from .device.__main__ import samples

HERE = Path(__file__).resolve().parent / "device"


def check(compiler, static, work):
    cmd = isolated(work, compiler)
    if static:
        require("libc.so.6" not in " ".join(map(str, cmd)), "static program required")
    copy(HERE / "capture.toml", work)
    plan = work / "capture.toml"
    original = plan.read_text()
    request = work / "requests.jsonl"
    for profile, choice in (("sparse", "parallel"), ("dense", "banked")):
        record = (HERE / (profile + ".jsonl")).read_text()
        request.write_text(record)
        batches = [json.loads(row) for row in record.splitlines()]
        args = [*cmd, "memory", "select", plan.name, "--requests", request.name]

        def select(*more):
            return json.loads(success(invoke(work, [*args, *more])))

        result = select()
        require(result["status"] == "compared" and not result["selected"]
                and result["fastest_on_trace"] == [choice], result)
        stats = {}
        for policy in ("arbitrate", "banked", "parallel"):
            _, stats[policy] = samples(batches, policy)
            measured, = [c for c in result["candidates"] if c["strategy"] == policy]
            require(measured["compatible"] and all(measured[k] == stats[policy][k]
                    for k in ("accepted", "reads", "cycles", "retries")), measured)
        selected = ["--select", choice, "--out", profile]
        plan.write_text(original + "max_cycles = 45\n")
        blocked = invoke(work, [*args, *selected])
        require(blocked.returncode == 2 and json.loads(blocked.stdout)["status"] == "rejected"
                and not (work / profile).exists(), blocked)
        plan.write_text(original)
        require(select(*selected)["selected"] == choice, "failed selection")
        source = profile + "/capture.xum"
        contract = json.loads(success(invoke(work, [*cmd, "memory", source,
                                                   "--check", profile + "/capture.json"])))
        require(contract["status"] == "matched" and contract["checked"] == 4, contract)
        request.write_text(record.replace('"data":9601', '"data":9602'))
        stale = invoke(work, [*args, *selected, "--check"])
        require(stale.returncode == 1 and "selection.lock" in stale.stderr, stale)
        request.write_text(record)
        require(select(*selected, "--check")["status"] == "checked", "rebuild did not match")

        rows, _ = samples(batches, choice)
        events = []
        for row in rows:
            for clk, moment in enumerate(("before", "after")):
                event = dict(inputs=dict(row["inputs"], clk=clk))
                if row[moment]:
                    event["expect"] = row[moment]
                events.append(json.dumps(event))
        (work / "events").write_text("\n".join(events) + "\n")
        for engine in (["interpreter", "orc"] if static else ["interpreter"]):
            trace = success(invoke(work, [*cmd, source, "--events", "events", "--engine", engine]))
            summary = json.loads(trace.splitlines()[-1])
            require(summary == dict(status="ok", events=len(events), checked=len(events)-1,
                                    engine=engine), summary)
            print(profile, choice, summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--static-orc", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory() as directory:
        check(args.compiler.resolve(strict=True), args.static_orc, Path(directory))
