"""Paired Linux CLI and V1 measurements for RTL and source-map delivery."""
import argparse
from collections import defaultdict
from itertools import permutations
import json
from math import ceil, exp, log, sqrt
import os
from pathlib import Path
import platform
from resource import getrusage, RUSAGE_CHILDREN
from shutil import copy
import subprocess
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns
import tomllib

from ..evidence_output import new_report, save_report
from .audit import require, token

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
DUAL = ("sv", "v", "map")
ALL = (*DUAL, "rtlil", "gates", "netmap")
CASES = (("mapping/xumi.toml", "TraceLane.xum", "a", "left$value", ALL),
         ("r8/system.toml", "SerialTx.xum", "uart_tx", "transmitter$tx", DUAL))
ORDERS = list(permutations("abr")) * 2


def prepare(root, manifest):
    data = tomllib.loads((EXAMPLES / manifest).read_text())
    # Neither fixed export nor its package manifest accepts external timing files.
    request = dict(version=1, top=data["source"], libs=data["libs"], images=data.get("images", {}))
    folder = root / Path(manifest).parent
    args = [request["top"]]
    for lib in request["libs"]:
        args.extend(["--lib", lib])
    for name, path in request["images"].items():
        args.extend(["--image", f"{name}={path}"])
    for path in (request["top"], *request["libs"], *request["images"].values()):
        dest = folder / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        copy((EXAMPLES / manifest).parent / path, dest)
    return folder, args, request


def child_ns():
    usage = getrusage(RUSAGE_CHILDREN)
    return round((usage.ru_utime + usage.ru_stime) * 1e9)


def cli(folder, exe, args, action, memory=False):
    with TemporaryDirectory(dir=folder) as temp:
        dest = Path(temp)
        if action == "export":
            command = ["export", *args, "--format", "sv", "--out", dest / "kit"]
        elif action == "verify":
            command = [*args, "--verify-map", "base.map", "--verify-sv", "base.sv", "--verify-v", "base.v"]
        elif action == "pair":
            command = [*args, "--emit", "sv", "--map", "-o", dest / "design.sv"]
        else:
            command = [*args, "--emit", action, "-o", dest / action]
        prefix = ["/usr/bin/time", "-f", "%M", "-o", dest / "peak"] if memory else []
        cpu = child_ns()
        start = perf_counter_ns()
        run = subprocess.run([*prefix, exe, *command], cwd=folder, capture_output=True, timeout=45)
        stats = dict(wall=perf_counter_ns() - start, cpu=child_ns() - cpu)
        require(run.returncode == 0 and not run.stderr, (exe, action, run.stderr[:400]))
        if memory:
            stats = dict(peak_kib=int((dest / "peak").read_text()))
        output = {str(p.relative_to(dest)): p.read_bytes()
                  for p in dest.rglob("*") if p.is_file() and p.name != "peak"}
        output["stdout"] = run.stdout
        return output, stats


def process_cpu(pid):
    return int(Path(f"/proc/{pid}/schedstat").read_text().split()[0])


def session(folder, exe, request, targets, edit):
    # Keep the data path independent of Python's JSON decoder and all diff checks.
    original = json.dumps(dict(request, emit=targets)).encode() + b"\n"
    edited = json.dumps(dict(request, emit=targets, overlays=edit)).encode() + b"\n"
    replies, samples = {}, {}
    launch = perf_counter_ns()
    with subprocess.Popen([exe, "--session-v1"], cwd=folder, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        for step, data in (("first", original), ("hot", original), ("edit", edited)):
            cpu = process_cpu(proc.pid)
            start = perf_counter_ns()
            proc.stdin.write(data)
            proc.stdin.flush()
            replies[step] = proc.stdout.readline()
            end = perf_counter_ns()
            samples[step] = dict(wall=end - start, cpu=process_cpu(proc.pid) - cpu)
            if step == "first":
                samples["start_to_reply"] = dict(wall=end - launch)
        status = Path(f"/proc/{proc.pid}/status").read_text().splitlines()
        samples["session"] = dict(peak_kib=next(int(x.split()[1]) for x in status if x.startswith("VmHWM:")))
        extra, err = proc.communicate(timeout=15)
        require(proc.returncode == 0 and not extra and not err, (targets, replies["first"][:180], err[:180]))
    return replies, samples


def sv_projection(dual):
    def drop_v(obj):
        # Delete the V location, never a user signal or instance named v.
        if isinstance(obj.get("v"), dict) and ("line" in obj["v"] or "lines" in obj["v"]):
            del obj["v"]
        return obj

    result = json.loads(dual, object_hook=drop_v)
    for definition in result["definitions"].values():
        generated = definition["generated"]
        definition["generated"] = {k: v for k, v in generated.items() if "sv" in v}
    return dict(result, target="sv", format="xumi-rtl-target-map-v1")


def reference(inputs, bins, leaf, name, wire, outputs_requested):
    # The clean CLI oracle for each artifact is independent of V1 reuse and output order.
    folder, args, request = inputs
    leaf = folder / leaf
    original = leaf.read_bytes()
    shifted = "// shifted origin\n" + original.decode()
    outputs = {}
    for step in ("edit", "first"):
        leaf.write_bytes(shifted.encode() if step == "edit" else original)
        outputs[step] = {key: cli(folder, bins["a"], args, key)[0][key] for key in outputs_requested}
    plain = outputs["first"]
    require(plain["sv"] != outputs["edit"]["sv"], f"{leaf}: edit is not visible")
    for key in DUAL:
        (folder / f"base.{key}").write_bytes(plain[key])
    expected = {key: {key: plain[key], "stdout": b""} for key in DUAL}
    for key in ("verify", "export"):
        expected[key] = cli(folder, bins["a"], args, key)[0]
    require(json.loads(expected["verify"]["stdout"])["verified"] == ["map", "sv", "v"], "verify scope")
    kit = expected["export"]
    require(kit["kit/design.sv"] == plain["sv"] and kit["kit/map.json"] == plain["map"]
            and kit["kit/manifest.json"] == kit["stdout"], "export vs CLI")
    pair = expected["pair"] = cli(folder, bins["b"], args, "pair")[0]
    require(pair["design.sv"] == plain["sv"] and not pair["stdout"]
            and json.loads(pair["design.sv.map.json"]) == sv_projection(plain["map"]), "single-target map")
    edit = {str(leaf.resolve()): shifted}
    for targets in dict.fromkeys((("sv",), DUAL, outputs_requested)):
        replies, _ = session(folder, bins["a"], request, targets, edit)
        for phase, raw in replies.items():
            reply = json.loads(raw)
            require(reply["ok"] and bool(reply["rebuilt"]) == (phase != "hot"), (targets, phase))
            actual = reply["artifacts"]
            require(set(actual) == set(targets), targets)
            for key in targets:
                data = outputs["edit" if phase == "edit" else "first"][key]
                want = json.loads(data) if key in ("map", "netmap") else data.decode()
                require(actual[key] == want, (targets, phase, key))
        expected[targets] = replies
    mapping = json.loads(plain["map"])
    driver = mapping["definitions"][mapping["top"]]["signals"][name]["drivers"]["drive"]
    for key in ("sv", "v"):
        require(token(plain[key].splitlines(), driver[key]).decode() == wire, (key, name))
    inventory = dict(sources=len(mapping["sources"]), definitions=len(mapping["definitions"]),
                     output_bytes={key: len(value) for key, value in plain.items()},
                     pair_map_bytes=len(pair["design.sv.map.json"]))
    return edit, expected, inventory


def measure(inputs, edit, expected, bins, window, cpu):
    folder, args, request = inputs
    for i, order in enumerate(ORDERS):
        for action, reference_data in expected.items():
            for pos, arm in enumerate(order):
                if action == "pair" and arm != "b":
                    continue
                base = dict(window=window, cpu_id=cpu, top=request["top"], round=i + 1, arm=arm, pos=pos)
                if isinstance(action, tuple):
                    name = "+".join(action)
                    data, metrics = session(folder, bins[arm], request, action, edit)
                else:
                    name = action
                    data, stats = cli(folder, bins[arm], args, action)
                    metrics = {"cli": stats}
                    if i < 3:
                        peak, metrics["cli_peak"] = cli(folder, bins[arm], args, action, memory=True)
                        require(peak == reference_data, (base, name, "peak mismatch"))
                require(data == reference_data, (base, name, "different bytes"))
                for step, fields in metrics.items():
                    yield dict(**base, action=name, step=step, **fields)


def summarize(rows):
    print("project / window / action / phase / metric | A / B / R medians | paired change | A:R noise")
    groups = defaultdict(dict)
    for row in rows:
        for metric in ("wall", "cpu", "peak_kib"):
            if metric in row:
                key = (row["top"], row["window"], row["action"], row["step"], metric)
                groups[key].setdefault(row["round"], {})[row["arm"]] = row[metric]
    summary = []
    for key, group in groups.items():
        units = "KiB" if key[-1] == "peak_kib" else "ms"
        scale = 1 if units == "KiB" else 1e6
        arms = "b" if key[2] == "pair" else "abr"
        series = {arm: sorted(r[arm] / scale for r in group.values()) for arm in arms}
        values = {arm: median(v) for arm, v in series.items()}
        item = dict(top=key[0], window=key[1], action=key[2], step=key[3], metric=key[4],
                    medians=values, units=units)
        if units == "KiB":
            item["maxima"] = {arm: v[-1] for arm, v in series.items()}
        else:
            item["p95"] = {arm: v[ceil(0.95 * len(v)) - 1] for arm, v in series.items()}
        extra = "candidate only"
        if arms == "abr":
            change = median(r["b"] / sqrt(r["a"] * r["r"]) for r in group.values()) - 1
            noise = exp(median(abs(log(r["a"] / r["r"])) for r in group.values())) - 1
            item.update(change=change, noise=noise)
            extra = f"{change:+.1%} | {noise:.1%}"
        print(*key, " | ", "/".join(f"{v:.4f}" for v in values.values()), units, "|", extra)
        summary.append(item)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--base-rev", required=True)
    parser.add_argument("--candidate-rev", required=True)
    parser.add_argument("--out", type=new_report, required=True)
    args = parser.parse_args()
    cpus = sorted(os.sched_getaffinity(0))
    rows = []
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        bins = {arm: copy(path, root / arm) for arm, path in
                (("a", args.baseline), ("b", args.candidate), ("r", args.baseline))}
        versions = {arm: subprocess.check_output([exe, "--version"], text=True).strip()
                    for arm, exe in bins.items()}
        cases, inventory = [], {}
        for manifest, leaf, name, wire, targets in CASES:
            inputs = prepare(root, manifest)
            edit, expected, inventory[manifest] = reference(inputs, bins, leaf, name, wire, targets)
            cases.append((inputs, edit, expected))
        for window, cpu in enumerate((cpus[0], cpus[-1])):
            os.sched_setaffinity(0, {cpu})
            for case in reversed(cases) if window else cases:
                rows.extend(measure(*case, bins, window, cpu))
    report = dict(baseline=args.base_rev, candidate=args.candidate_rev, versions=versions, cases=inventory,
                  uname=list(platform.uname()), python=platform.python_version(),
                  rustc=subprocess.check_output(["rustc", "--version"], text=True).strip(),
                  raw_units="ns; peak_kib in KiB", summary=summarize(rows), rows=rows)
    save_report(args.out, json.dumps(report, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
