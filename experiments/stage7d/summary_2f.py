"""Reconcile 7d.2 across the same ten workloads, binaries and validation boundaries."""

import argparse
from contextlib import redirect_stdout
from io import StringIO
from itertools import product
import json
from pathlib import Path
import shutil
from statistics import median

from ..legacy_release import source as original
from . import feedback, interactive, long_session, paired, sampling, short, transport
from . import summary_2a, summary_2e
from .cases import SUITES, workloads
from .measure import ENGINES, digest, version
from .sampling import BUILDS, CASES, sources
from .summary import line, ms, read, spread, table

PRIOR = Path(__file__).resolve().parents[2] / "docs/measurements/pre-7d2"
# baseline, candidate, number of pairs for each of the ten cases
LAYOUT = {
    "default": ("old/profile_replay", "new/profile_replay", 10),
    "old": ("old/profile_replay", "old/sorted", 10),
    "new": ("new/profile_replay", "new/sorted", 10),
    "sorted": ("old/sorted", "new/sorted", 10),
    "recheck": ("new/profile_replay", "new/sorted", 20),
    "compiled-profile_replay": ("compiled/profile_replay", "new/profile_replay", 10),
    "compiled-sorted": ("compiled/sorted", "new/sorted", 10),
}
MEASUREMENTS = ("interactive", "interactive-repeat", "transport", "edits-paired",
                "extended/edits-paired", "long-session", "long-repeat", "short", "short-repeat",
                "overall", "overall-repeat", "feedback", "feedback-repeat",
                "base/profile", "extended/profile", "base/replay", "extended/replay")
FILES = ([f"{name}.{ext}" for name, ext in product(MEASUREMENTS, ("csv", "json"))]
         + [f"layout/{name}-{suite}.csv" for name, suite in product(LAYOUT, SUITES)])
BINARIES = {p for a, b, _ in LAYOUT.values() for p in (a, b)} | {
    "old/xdl", "new/xdl", "old/instrumented", "new/instrumented"}


def load(path):
    return json.loads(path.read_text())


def archive(root, target, layout_cpu):
    """Keep only the formal data, excluding build trees, logs and smoke runs."""
    hashes = {name: digest(root / name) for name in FILES}
    binaries = {name: digest(root / name) for name in sorted(BINARIES)}
    sizes = {k: (root / k).stat().st_size for k in ("old/xdl", "new/xdl")}
    manifest = dict(files=hashes, binaries=binaries, sizes=sizes, layout_cpu=layout_cpu,
                    rustc=version("rustc", "--version"), ld=version("ld", "--version"))
    target.mkdir(parents=True, exist_ok=False)
    for name in FILES:
        (target / name).parent.mkdir(exist_ok=True)
        shutil.copyfile(root / name, target / name)
    (target / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")


def inventory(root):
    manifest = load(root / "manifest.json")
    if manifest["files"] != {name: digest(root / name) for name in FILES}:
        raise ValueError("changed or incomplete archive")
    binaries = manifest["binaries"]
    if set(binaries) != BINARIES or len(set(binaries.values())) != len(BINARIES):
        raise ValueError("wrong binary inventory or identical comparison builds")
    pair = {"baseline": binaries["old/xdl"], "candidate": binaries["new/xdl"]}
    formal = {"short": 404, "short-repeat": 1010, "edits-paired": 404, "extended/edits-paired": 404,
              "overall": 20, "overall-repeat": 10, "feedback": 12, "feedback-repeat": 16,
              "interactive": 101, "interactive-repeat": 1010, "transport": 7}
    for name in MEASUREMENTS:
        meta = load(root / f"{name}.json")
        if name in formal and meta["rounds"] != formal[name]:
            raise ValueError(f"{name}: wrong round count")
        if name.startswith("overall"):
            expected = dict(baseline=binaries["old/profile_replay"],
                            candidate=binaries["new/profile_replay"], overall=True,
                            baseline_profile=binaries["old/instrumented"],
                            candidate_profile=binaries["new/instrumented"])
        elif name.startswith("long-") or name.endswith("/replay"):
            expected = dict(compiler=pair["candidate"])
        elif name.endswith("/profile"):
            expected = dict(compiler=pair["candidate"], ordinary=binaries["new/profile_replay"],
                            instrumented=binaries["new/instrumented"], capture="slots")
        else:
            expected = pair
        if any(meta.get(k) != v for k, v in expected.items()):
            raise ValueError(f"{name}: inconsistent build or mode")
        if name.endswith("edits-paired") or "/" in name:
            suite = "extended" if name.startswith("extended/") else "base"
            if meta.get("suite", "base") != suite:
                raise ValueError(f"{name}: wrong suite")
            if not name.endswith("/profile") and meta["sources"] != sources(workloads(suite), source=original):
                raise ValueError(f"{name}: different design sources")
        if name.endswith("edits-paired") and meta["csv_sha256"] != digest(root / f"{name}.csv"):
            raise ValueError(f"{name}: changed edits")
    for first, second in [("overall", "overall-repeat"), ("feedback", "feedback-repeat"),
                          ("short", "short-repeat"), ("interactive", "interactive-repeat"),
                          ("long-session", "long-repeat"), ("base/replay", "extended/replay")]:
        a, b = [load(root / f"{run}.json") for run in (first, second)]
        if any(a[key] != b[key] for key in ("kernel", "python", "cpus")):
            raise ValueError(f"{first}: different host settings in second measurement")
    return binaries


def layout(root, binaries):
    results = {}
    for name, (a, b, rounds) in LAYOUT.items():
        probes = dict(baseline=binaries[a], candidate=binaries[b])
        for suite in SUITES:
            path = root / f"layout/{name}-{suite}.csv"
            with redirect_stdout(StringIO()):
                pairs = paired.summary(path, probes, suite, rounds)
            for (case,), rows in pairs.items():
                results[case, name] = median(int(r["candidate_ns"])/int(r["baseline_ns"])
                                             for r in rows) - 1
    table(["负载", "双默认", "旧版排序", "新版排序", "双排序", "新版排序复测", "对预编译版", "对预编译版双排序"])
    for case in CASES:
        line(case, *(f"{results[case, name]:+.1%}" for name in LAYOUT))


def engines(root, suite, kernels, complete):
    frozen = SUITES[suite]
    original = PRIOR / "base" if suite == "base" else PRIOR
    prior = read(original / "profile.csv", ("case",), [(k,) for k in frozen], 7, frozen)
    profile = read(root / suite / "profile.csv", ("case",), [(k,) for k in frozen], 7, frozen)
    direct = read(root / suite / "replay.csv", ("case", "engine"), product(frozen, ENGINES), 7, frozen)
    numeric = load(root / suite / "profile.json")["arithmetic"]
    if load(root / suite / "replay.json")["rounds"] != 7:
        raise ValueError(f"{suite}: expected seven engine rounds")
    for i, case in enumerate(workloads(suite)):
        name = case.name
        for engine in ENGINES:
            expected_bytes = complete[name, "default" if engine == "rust" else "icarus"][0]["trace_bytes"]
            for r in direct[name, engine]:
                feedback.validate_trial(r, engine != "rust")
                shift = (int(r["round"]) + int(r["position"]) - 2 + i) % 3
                if (not 1 <= int(r["position"]) <= 3 or ENGINES[shift] != engine
                        or r["trace_bytes"] != expected_bytes):
                    raise ValueError(f"{name}: incorrect engine schedule or output size")
        sample = kernels[name, "candidate"][0]
        for r in profile[name,]:
            n = int(r["samples"])
            if (numeric[name] != sampling.expected_arithmetic(name)
                    or r["first"] != ("file", "pipe")[(i + int(r["round"]) - 1) % 2]
                    or any(r[k] != sample[k] for k in ("nodes", "encoded_bytes", "settles"))
                    or int(r["encoded_bytes"]) != int(direct[name, "rust"][0]["trace_bytes"]) + len(str(n))-1
                    or sum(int(r[k]) for k in sampling.PARTS) != int(r["instrumented_ns"])
                    or int(r["validate_ns"])+int(r["drive_ns"]) > int(r["dispatch_ns"])
                    or min(int(r[k]) for k in ("kernel_ns", "pipe_ns", "file_ns")) <= 0):
                raise ValueError(f"{name}: invalid profile, observation count or encoding")
    table(["负载", "前两条 ms，Xumi / I / V", "完整 ms，Xumi / I / V", "内核 ms，Xumi / I / V",
           "峰值 KiB，Xumi / I / V", "解码 / 编码 ms"])
    for name in frozen:
        runs = [direct[name, engine] for engine in ENGINES]
        raw = profile[name,]

        def times(field, groups):
            return " / ".join(f"{ms(rows, field):.3f}" for rows in groups)

        line(name, times("first_two_ns", runs), times("total_ns", runs),
             times("kernel_ns", [raw, *runs[1:]]),
             " / ".join(str(median(int(r["peak_kib"]) for r in group)) for group in runs),
             f"{ms(raw, 'decode_ns'):.3f} / {ms(raw, 'encode_ns'):.3f}")
    print()
    return {case: (prior[case,], profile[case,]) for case in frozen}


def paired_gain(groups, case):
    a, b = (groups[case, build] for build in BUILDS)
    gain = median((int(x["kernel_ns"]) - int(y["kernel_ns"])) / int(x["kernel_ns"])
                  for x, y in zip(a, b, strict=True))
    return gain, spread(a, "kernel_ns")[1] / 100


def targets(profiles, first, repeat):
    table(["负载", "冻结基线 ms", "目标 ms", "本次七轮 ms", "20 对降幅 / 旧波动带",
           "10 对降幅 / 旧波动带", "达标"])
    for case in CASES:
        old, new = profiles[case]
        base, current = ms(old, "kernel_ns"), ms(new, "kernel_ns")
        gains = [paired_gain(g, case) for g in (first, repeat)]
        passed = current <= 0.8 * base and all(g >= 0.20 and g > band for g, band in gains)
        line(case, base, 0.8*base, current, *(f"{g:.1%} / {band:.1%}" for g, band in gains),
             "是" if passed else "跟踪")


def summary(root):
    binaries = inventory(root)
    print("### 交互和构建\n")
    summary_2a.validate(root)
    for suffix in ("", "-repeat"):
        interactive.summarize(root / f"interactive{suffix}.csv", source=original)
        print()
        short.summary(root / f"short{suffix}.csv", source=original)
        print()
    for suite in SUITES:
        path = (root / "extended" if suite == "extended" else root) / "edits-paired.csv"
        summary_2a.edit_table(path, load(path.with_suffix(".json"))["rounds"], suite)
        print()
    histories = [long_session.validate(root / f"long-{k}.csv") for k in ("session", "repeat")]
    summary_2e.compare(*histories)
    for rows in histories:
        long_session.print_summary(rows)
        print()
    print("### 完整耗时和输出路径\n")
    for name in ("feedback", "feedback-repeat"):
        complete = feedback.summary(root / f"{name}.csv", source=original)
        print()
    transport.summary(root / "transport.csv")
    print("### 内核与分配\n")
    runs = []
    for name in ("overall", "overall-repeat"):
        runs.append(sampling.summary(root / f"{name}.csv", source=original))
        print()
    print("### 三引擎与目标\n")
    profiles = {}
    for suite in SUITES:
        profiles.update(engines(root, suite, runs[0], complete))
    targets(profiles, *runs)
    print("\n### 链接布局与对照版本\n")
    layout(root, binaries)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("--archive", type=Path, help="copy a completed run into a new results directory")
    cli.add_argument("--layout-cpu", type=int)
    args = cli.parse_args()
    if args.archive:
        if args.layout_cpu is None:
            cli.error("supply the CPU used for the layout runs")
        archive(args.root, args.archive, args.layout_cpu)
    summary(args.archive or args.root)
