"""Check two repeated release workloads against child CPU accounting."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import resource
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ..stage74probe.verify import timings
from ..stage74systems import build
from . import digest, encoded, expect, order
from .report import names, percentiles, require


def child(cmd, work):
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    start = perf_counter_ns()
    p = subprocess.run(cmd, cwd=work, check=True, capture_output=True, timeout=120)
    elapsed = perf_counter_ns()-start
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    user = round((after.ru_utime - before.ru_utime) * 1e9)
    system = round((after.ru_stime - before.ru_stime) * 1e9)
    return dict(wall_ns=elapsed, user_ns=user, system_ns=system), p.stdout, p.stderr


def setup(case, name, tools, work):
    args = [case["top"]]
    for path in case["libs"]:
        args.extend(["--lib", path])
    for key, path in case["images"].items():
        args.extend(["--image", f"{key}={path}"])
    if name == "r8":
        lines = [json.dumps(r, separators=(",", ":")).encode()+b"\n" for r in case.pop("rows")]
        (work / "checked.jsonl").write_bytes(b"".join(lines))
        (work / "case.json").write_bytes(encoded(case))
        return (args+["--events", "checked.jsonl", "--batch-size", "256"],
                expect(lines, True), {"checked": digest(work/"checked.jsonl")})
    flags = ["--verify-map", "netmap"]
    files = {}
    for kind in ("sv", "v", "rtlil", "gates", "netmap"):
        for binary, _ in tools.values():
            target = work / kind
            target.unlink(missing_ok=True)
            cmd = [binary, *args, "--emit", kind, "-o", kind]
            p = subprocess.run(cmd, cwd=work, check=True, capture_output=True, timeout=120)
            current = digest(target)
            require(not p.stdout and not p.stderr and current == files.setdefault(kind, current),
                    "changed source map or output")
        if kind != "netmap":
            flags.extend(["--verify-"+kind, kind])
    return args + flags, None, files


def run(work, tools):
    systems = build(work, tools["base"][0], before=True)
    results = {}
    for name in ("r8", "r6c"):
        args, want, identity = setup(systems[name], name, tools, work)
        row = results[name] = dict(identity=identity, runs=[])
        for r in range(1, 8):
            for label in order(names().index(name), r):
                binary, probe = tools["base" if label == "repeat" else label]
                value, data, err = child([binary, *args], work)
                require(not err, f"unexpected diagnostics {err[:200]}")
                if name == "r8":
                    require(data == want, "changed R8 pin observations")
                    extra, trace, phases = child([probe, "case.json", "checked.jsonl"], work)
                    require(trace == want, "changed probe observations")
                    value.update({"probe_"+k: v for k, v in extra.items()})
                    value["kernel_ns"] = timings(phases)["kernel_ns"]
                else:
                    result = json.loads(data)
                    require(result.get("ok") is True and result["verified"] ==
                            ["map", "gates", "rtlil", "sv", "v"], "bad map check")
                checksum = sha256(data).hexdigest()
                require(checksum == row.setdefault("sha256", checksum), "different replies")
                row["runs"].append(dict(label=label, round=r, values=value))
            print(name, r, flush=True)
    return results


def summarize(raw):
    from statistics import median
    summary = {}
    require(set(raw["cases"]) == {"r6c", "r8"}, "missing CPU workload")
    for name, row in raw["cases"].items():
        table = summary[name] = {}
        labels = [(r, k) for r in range(1, 8) for k in order(names().index(name), r)]
        runs = row["runs"]
        require([(s["round"], s["label"]) for s in runs] == labels, "missing CPU measurement")
        prefixes = ["", "probe_"] if name == "r8" else [""]
        for prefix in prefixes:
            for key in ["wall", "cpu"] + (["kernel"] if prefix else []):
                groups = {k: [] for k in ("base", "test", "repeat")}
                for sample in runs:
                    v = sample["values"]
                    cpu = v[prefix+"user_ns"] + v[prefix+"system_ns"]
                    elapsed = v[prefix+"wall_ns"]
                    require(cpu > 0 and elapsed > 0, "invalid CPU accounting")
                    val = {"wall": elapsed, "cpu": cpu}.get(key, v.get("kernel_ns"))
                    require(val > 0, "invalid timing")
                    groups[sample["label"]].append(val)
                t = table[prefix+key+"_ns"] = {k: percentiles(v) for k, v in groups.items()}
                change = lambda k: [(b/a-1)*100 for a, b in zip(groups["base"], groups[k], strict=True)]
                t["delta_pct"] = round(median(change("test")), 3)
                t["noise_pct"] = round(median(map(abs, change("repeat"))), 3)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("compiler", "probe", "candidate", "candidate-probe", "out"):
        parser.add_argument("--"+key, required=True, type=Path)
    parser.add_argument("--cpu", type=int, required=True)
    options = parser.parse_args()
    os.sched_setaffinity(0, {options.cpu})
    tools = {k: [c.resolve(strict=True), p.resolve(strict=True)] for k, c, p in [
        ("base", options.compiler, options.probe), ("test", options.candidate, options.candidate_probe)]}

    def identity():
        return {k: dict(compiler=digest(c), probe=digest(p)) for k, (c, p) in tools.items()}

    raw = dict(cpu=options.cpu, tools=identity(), start_load=os.getloadavg())
    with TemporaryDirectory() as tmp:
        raw["cases"] = run(Path(tmp), tools)
    require(raw["tools"] == identity(), "changed tools")
    raw["end_load"] = os.getloadavg()
    raw["summary"] = summarize(raw)
    with options.out.open("x") as f:
        print(json.dumps(raw, sort_keys=True, indent=2), file=f)


if __name__ == "__main__":
    main()
