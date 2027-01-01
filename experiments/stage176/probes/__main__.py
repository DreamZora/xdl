"""Compare a preview's input origins and event witness on the same draft."""
import argparse
import json
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory

from experiments.stage78lang import require
from experiments.stage133bind.sandbox import isolate
from experiments.stage172.system.oracle import suite
from experiments.stage172.system.vectors import HERE, jsonl
from .. import invoke

READING = "sampler.heat.reading"
LIBS = ["--lib", "burst.xum", "--lib", "replies.xum", "--library-root", "cdc"]


def check_source(report, view, source):
    context = report["context"]
    signal = context["signals"][READING]
    require(context["view"] == view, context["view"])
    require(signal["type"] == "uint[16]" and signal["width"] == 16, signal)
    require(signal["data"] == ["sampler." + source], signal)


def probe(exe, engine, config, checked):
    with TemporaryDirectory() as directory:
        work = Path(directory)
        for name in ["burst.xum", "hand/replies.xum", "probes.json", "sampler.xum.in", config + ".toml"]:
            copyfile(HERE / name, work / Path(name).name)
        copytree(HERE.parents[1] / "stage167/lib", work / "cdc")
        cmd = [*isolate(exe, work), "/xumi"]
        run = invoke(cmd, "expand", "sampler.xum.in", "--config", config + ".toml",
                     "-o", "sampler.xum", *LIBS)
        require(json.loads(run.stdout)["compiled"], run.stdout)
        original = (work / "sampler.xum").read_text()
        wrong = original
        for label, before, after in [("channel_a", "temp", "volts"), ("channel_b", "volts", "temp")]:
            site = f"{label}, commands.dst.data), reading = "
            require(wrong.count(site + before) == 1, site)
            wrong = wrong.replace(site + before, site + after)
        (work / "wrong.xum").write_text(wrong)
        (work / "repaired.xum").write_text(original)
        rows = suite(config)
        require(len(rows) == checked + 1 and rows[33][2]["payload"] == 16, config)
        (work / "events.jsonl").write_text(jsonl(rows))
        plan = {"tests": [{"name": "readings", "events": "events.jsonl"}], "wiring": "probes.json"}
        (work / "plan.json").write_text(json.dumps(plan))
        args = ["assist", "sampler.xum", *LIBS, "--review", "plan.json", "--context", "--path", READING]
        baseline = invoke(cmd, *args)
        base = json.loads(baseline.stdout)
        check_source(base, "baseline", "temp")
        require(base["review"]["context"]["first"] is None, base["review"]["context"])
        (work / "baseline.json").write_text(baseline.stdout)
        args += ["--baseline", "baseline.json"]
        draft = invoke(cmd, *args, "--replace", "sampler.xum=wrong.xum", "--full", code=1)
        rejected = json.loads(draft.stdout)
        check_source(rejected, "draft", "volts")
        review = rejected["review"]
        diagnostic = review["wiring"]["diagnostic"]
        mismatch = (READING, "expected sampler.temp", "got sampler.volts")
        require(diagnostic["code"] == "E_WIRING" and
                all(item in diagnostic["message"] for item in mismatch), diagnostic)
        first = review["context"]["first"]
        expected = dict(test="readings", index=34, phase="after", signal="payload", expected=16, actual=201)
        require(all(first[key] == value for key, value in expected.items()), first)
        require(review["status"] == "rejected" and review["draft"] == "discarded", review["status"])

        # Even a whitespace-only edit to the independent contract invalidates the baseline.
        contract = work / "probes.json"
        text = contract.read_text()
        contract.write_text(text + "\n")
        stale = json.loads(invoke(cmd, *args, "--limit", "1", code=2).stdout)
        require(stale["diagnostic"]["code"] == "E_STALE" and "context" not in stale, stale)
        contract.write_text(text)
        run = invoke(cmd, *args, "--replace", "sampler.xum=repaired.xum", "--full")
        fixed = json.loads(run.stdout)
        check_source(fixed, "draft", "temp")
        review = fixed["review"]
        require(review["status"] == "checked" and review["context"]["first"] is None, config)
        require(review["wiring"]["status"] == "matched" and review["wiring"]["checked"] == 2,
                review["wiring"])
        require(review["selection"]["scope"] == "full" and review["selection"]["selected"] == ["readings"]
                and review["selection"]["deferred"] == [], review["selection"])
        require(review["tests"]["readings"]["checked"] == checked, review["tests"])
        require((work / "sampler.xum").read_text() == original, "draft escaped into project")

        # Independent of assist, compare both the failing prefix and complete replay.
        replay = [*LIBS, "--events", "events.jsonl", "--engine", engine]
        fault = invoke(cmd, "wrong.xum", *replay, code=1)
        require("E_MISMATCH: event 34 signal=payload expected=16 actual=201" in fault.stderr, fault.stderr)
        prefix = list(map(json.loads, fault.stdout.splitlines()))
        run = invoke(cmd, "sampler.xum", *replay)
        trace = list(map(json.loads, run.stdout.splitlines()))
        require(trace.pop() == dict(status="ok", events=len(rows), checked=checked, engine=engine), config)
        require(prefix == trace[:33], "wrong first-failure prefix")
        for i, (row, (_, _, pins)) in enumerate(zip(trace, rows, strict=True), 1):
            require(row["event"] == i and (pins is None or row["after"] == pins), row)
        return dict(config=config, engine=engine, rejected=expected, matched=2,
                    checked=checked, prefix=len(prefix), stale=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--jit", type=Path)
    args = parser.parse_args()
    binaries = [(args.compiler, "interpreter")]
    if args.jit:
        binaries.append((args.jit, "orc"))
    reports = [probe(exe, engine, config, checked) for exe, engine in binaries
               for config, checked in (("red", 979), ("blue", 1119))]
    print(json.dumps(reports, indent=2))


if __name__ == "__main__":
    main()
