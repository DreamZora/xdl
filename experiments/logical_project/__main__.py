"""Measure the same explicit-event build with and without a persistent package cache."""

import argparse
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
import platform
import shutil
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from xumi_tools.project import ProjectError, build, digest, encoded

HERE = Path(__file__).parent.resolve()
FIXTURE = HERE / "workspace"
VECTORS = HERE.parents[1] / "examples/stage10/events.jsonl"
ALL = ["@root", "high", "low"]
# Edit name, expected cache misses (None for failures), first diagnostic.
STEPS = [
    ("initial", ALL, None),
    ("unchanged", [], None),
    ("interface", ["@root", "low"], None),
    ("undo_interface", [], None),
    ("implementation", ALL, None),
    ("undo_implementation", [], None),
    ("unused", ALL, None),
    ("undo_unused", [], None),
    ("missing", None, "E_IMPORT"),
    ("conflict", None, "E_LIBRARY"),
    ("wrong_vectors", None, "E_MISMATCH"),
    ("alternate", ALL, None),
    ("restore", [], None),
]


def require(ok, why):
    if not ok:
        raise ValueError(why)


def alternate_vectors():
    # Two rising-edge registers. At each rising edge sample the previous
    # inputs, then keep the output unchanged until the next rising edge.
    previous = visible = None
    rows = []
    for line in VECTORS.read_text().splitlines():
        sample = json.loads(line)
        pins = sample["inputs"]
        if pins["clk"]:
            visible, previous = previous, pins["lhs"] + ((pins["rhs"] + 1) % 16)
        sample["expect"]["sum"] = visible
        rows.append(json.dumps(sample))
    return "\n".join(rows) + "\n"


def edit(root, name):
    def change(path, old, new):
        text = (FIXTURE / path).read_text()
        require(text.count(old) == 1, f"{name}: expected exactly one {old} in {path}")
        (root / path).write_text(text.replace(old, new))

    if name == "initial":
        with (root / "xumi.toml").open("a") as manifest:
            manifest.write('\n[tests]\nshort="events.jsonl"\n')
        shutil.copyfile(VECTORS, root / "events.jsonl")
    elif name == "interface":
        change("low/Lower.xum", "module Lower(", "module Lower[W: pos = 4](")
        file = root / "low/Lower.xum"
        file.write_text(file.read_text().replace("out lo: uint[4]", "out lo: uint[W]"))
    elif name == "implementation":
        change("normal/Add.xum", "a +& b", "b +& a")
    elif name == "unused":
        change("lib/Spare.xum", "drive q = d", "drive q = !d")
    elif name.startswith("undo_"):
        path = {"undo_interface": "low/Lower.xum", "undo_implementation": "normal/Add.xum",
                "undo_unused": "lib/Spare.xum"}[name]
        shutil.copyfile(FIXTURE / path, root / path)
    elif name == "missing":
        change("low/xumi.toml", '"basic.ops" = "../normal/ops.xum"', "")
    elif name in ("conflict", "wrong_vectors"):
        package = "low" if name == "conflict" else "high"
        change(package + "/xumi.toml", "../normal/", "../alternate/")
    elif name == "alternate":
        (root / "events.jsonl").write_text(alternate_vectors())
    elif name == "restore":
        for package in ("low", "high"):
            shutil.copyfile(FIXTURE / package / "xumi.toml", root / package / "xumi.toml")
        shutil.copyfile(VECTORS, root / "events.jsonl")


def measured(manifest, compiler, cache):
    start = perf_counter_ns()
    try:
        value = build(manifest, compiler, events=True, cache=cache, write_lock=True)
    except ProjectError as error:
        value = error
    return value, (perf_counter_ns() - start) // 1000


def inspect(name, misses, code, cold, hot):
    if code:
        require(all(isinstance(v, ProjectError) and v.code == code for v in (cold, hot)), name)
        require(cold.context == hot.context and str(cold) == str(hot), f"{name}: diagnostics differ")
        issue = dict(code=code)
        if code == "E_MISMATCH":
            event = hot.context["diagnostic"]["event"]
            require((event["index"], event["signal"], event["expected"], event["actual"])
                    == (4, "sum", 29, 30), "wrong first mismatching event")
            issue["event"] = event
        return issue
    for item in (cold, hot):
        if isinstance(item, ProjectError):
            raise item
    require(cold.artifacts == hot.artifacts, f"{name}: top artifacts differ")
    units = hot.report["units"]
    normalized = {k: dict(v, state="rebuilt") for k, v in units.items()}
    require(dict(hot.report, units=normalized) == cold.report, f"{name}: unit reports differ")
    hits = sorted(k for k, v in units.items() if v["state"] == "reused")
    require(sorted(set(units) - set(hits)) == misses, f"{name}: unexpected hits {hits}")
    root = units["@root"]
    trace = root["traces"]["short"]
    require(trace["events"] == trace["checked"] == 6, name)
    require(root["unused_members"] == ["lib/Spare.xum"], name)
    require(len(hot.report["bindings"]) == 4, name)
    return dict(hits=hits, rebuilt=misses, trace_sha256=trace["sha256"],
                artifacts_sha256=sha256(encoded(root["sha256"])).hexdigest(),
                unit_keys={k: v["key"] for k, v in units.items()},
                signature_sha256={k: v["sha256"]["signature"] for k, v in units.items()})


def run_round(compiler, index):
    with TemporaryDirectory() as temp:
        root = shutil.copytree(FIXTURE, Path(temp) / "workspace")
        manifest, cache = root / "xumi.toml", Path(temp) / "cache"
        results = {}
        for step, (name, misses, code) in enumerate(STEPS):
            edit(root, name)
            paths = {"hot": cache, "cold": None}
            order = ["cold", "hot"] if (index + step) % 2 == 0 else ["hot", "cold"]
            values, sample = {}, dict(first=order[0])
            if code:
                before = (root / "xumi.lock").read_bytes(), set(cache.iterdir())
            for mode in order:
                values[mode], sample[mode + "_us"] = measured(manifest, compiler, paths[mode])
            summary = inspect(name, misses, code, **values)
            if code:
                require(before == ((root / "xumi.lock").read_bytes(), set(cache.iterdir())),
                        f"{name}: failed build published a lock or cache entry")
            results[name] = (summary, sample)
        return results


def percentiles(samples, mode):
    values = sorted(s[mode + "_us"] for s in samples)
    return {f"p{p}": values[ceil(len(values) * p / 100) - 1] for p in (50, 95)}


def verify(report):
    steps = report["steps"]
    require(set(steps) == {name for name, _, _ in STEPS}, "unexpected set of steps")
    require(report["rounds"] >= 2 and report["rounds"] % 2 == 0, "unbalanced rounds")
    first = steps["wrong_vectors"]["event"]
    require((first["index"], first["signal"], first["expected"], first["actual"])
            == (4, "sum", 29, 30), "unexpected mismatch")
    original = steps["initial"]
    for idx, (name, misses, code) in enumerate(STEPS):
        result = steps[name]
        samples = result["samples"]
        require(len(samples) == report["rounds"] and all(
            row["first"] == ("cold" if (i + idx) % 2 == 0 else "hot")
            and min(row["cold_us"], row["hot_us"]) > 0 for i, row in enumerate(samples)), name)
        for mode in ("cold", "hot"):
            require(result[mode + "_us"] == percentiles(samples, mode), name)
        if code:
            require(result["code"] == code and "hits" not in result, name)
            continue
        expected = misses if name != "initial" else []
        changed = sorted(k for k in ALL if result["unit_keys"][k] != original["unit_keys"][k])
        require(changed == expected and result["rebuilt"] == misses, name)
        require(result["hits"] == sorted(set(ALL) - set(misses)), name)
        interface = [k for k in ALL if result["signature_sha256"][k] != original["signature_sha256"][k]]
        require(interface == (["low"] if name == "interface" else []), name)
        different = result["artifacts_sha256"] != original["artifacts_sha256"]
        require(different == (name in ["interface", "implementation", "alternate"]), name)
        require((result["trace_sha256"] != original["trace_sha256"]) == (name == "alternate"), name)


def run(compiler, rounds):
    require(rounds >= 2 and rounds % 2 == 0, "need an even number of rounds >= 2")
    steps = {}
    identity = digest(compiler)
    for i in range(rounds):
        for name, (summary, sample) in run_round(compiler, i).items():
            record = steps.setdefault(name, dict(result=summary, samples=[]))
            require(record["result"] == summary, f"{name}: inconsistent repeated results")
            record["samples"].append(sample)
    require(identity == digest(compiler), "compiler changed during measurement")
    for row in steps.values():
        row.update(row.pop("result"))
        for mode in ("cold", "hot"):
            row[mode + "_us"] = percentiles(row["samples"], mode)
    report = dict(compiler=identity, platform=platform.system() + "-" + platform.machine(),
                  python=platform.python_version(), rounds=rounds, steps=steps)
    verify(report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--rounds", type=int, default=12)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    report = run(args.compiler.resolve(strict=True), args.rounds)
    if args.json:
        with args.json.open("xb") as stream:
            stream.write(encoded(report))
    for name, row in report["steps"].items():
        print(name, row.get("hits", row.get("code")), row["cold_us"], row["hot_us"])


if __name__ == "__main__":
    main()
