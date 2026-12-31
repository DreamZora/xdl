"""Audit engine identity and derive scope-limited decisions from the raw sweeps."""

import argparse
from fractions import Fraction
import json
from pathlib import Path
from statistics import median

from ..legacy_release import source as original
from . import engine_errors, engine_packed, engine_paths, long_session, short
from .cases import workloads
from .engine_cases import ENGINES, lengths
from .interactive import percentiles
from .measure import digest
from .orc_measure import unique_fields
from .summary import line, table

PATHS = ("paths", "paths-repeat")
PACKED = ("packed", "packed-repeat")
SHORT_PACKED = "packed-short"
SESSIONS = tuple(f"session-{engine}" for engine in ENGINES)
FILES = (*PATHS, *PACKED, SHORT_PACKED, "short", *SESSIONS)
ROUTES = {"cli": "cli_ns", "session": "session_ns", "packed": "elapsed_ns"}


def compare(base, candidate):
    """Keep comparisons exact at a tie, including even-sized samples."""
    center = median(base)
    band = Fraction(3) * Fraction(median(abs(v-center) for v in base)) / Fraction(center)
    gain = 1 - median(Fraction(y, x) for x, y in zip(base, candidate, strict=True))
    p95 = percentiles(base)[1]
    tail = Fraction(percentiles(candidate)[1], p95) - 1
    return dict(base_ns=center, orc_ns=median(candidate), gain=float(gain), band=float(band),
                passes=gain > band, p95_change=float(tail), p95_ok=tail <= max(Fraction(1, 20), band))


def intervals(sizes, passed):
    """List adjacent measured endpoints. Never fill gaps or extrapolate."""
    return [(a, b) for a, b in zip(sizes, sizes[1:]) if passed[a] and passed[b]]


def comparison(groups, metric):
    candidate = [r[metric] for r in groups["orc"]]
    return {k: compare([r[metric] for r in groups[k]], candidate)
            for k in ("interpreter", "static") if k in groups}


def decide(sizes, sweeps, tails, default_ok):
    # Both builds must pass in each collection where they are available.
    passed = {n: all(pair["passes"] for sweep in sweeps for pair in sweep[n].values())
              for n in sizes}
    adjacent = intervals(sizes, passed)
    tail_ok = all(pair["p95_ok"] for sample in tails for pair in sample.values())
    if not adjacent:
        reason = "no_repeatable_adjacent_gain"
    elif not default_ok:
        reason = "default_short_regression"
    elif not tail_ok:
        reason = "orc_short_regression"
    else:
        reason = "candidate_for_measured_scope"
    return dict(adjacent=adjacent, default_short_ok=default_ok, orc_short_ok=tail_ok, reason=reason)


def verify_meta(meta, errors, previous):
    if any(meta[name].get("extended", False) for name in FILES):
        raise ValueError("extended sweeps cannot replace the primary measurements")
    ref = meta["paths"]
    for name, item in meta.items():
        if any(item[k] != ref[k] for k in ("cpus", "kernel", "python", "processor")):
            raise ValueError(f"{name}: different machine or measurement environment")
    for name in (*PATHS, *PACKED, SHORT_PACKED):
        if any(meta[name][k] != ref[k] for k in ("sources", "time_sha256", "time")):
            raise ValueError(f"{name}: changed sources or timer")
    if (any(errors[k] != ref[k] for k in ("standalone", "compiler"))
            or any(meta["paths-repeat"][k] != ref[k] for k in
                   ("compiler", "standalone", "rounds", "short", "version"))
            or any(meta["short"][k] != want for k, want in
                   (("candidate", ref["standalone"]), ("baseline", previous),
                    ("versions", [ref["version"]]*2)))):
        raise ValueError("unexpected build for CLI, failure checks or short feedback")
    pack = meta["packed"]
    for name in (*PACKED, SHORT_PACKED):
        if any(meta[name][k] != pack[k] for k in ("probe", "llvm", "repeats")):
            raise ValueError(f"{name}: changed reuse probe or LLVM")
        if bool(meta[name].get("short_only")) != (name == SHORT_PACKED):
            raise ValueError(f"{name}: wrong length sweep")
    if meta["packed-repeat"]["rounds"] != pack["rounds"]:
        raise ValueError("incomplete repeated sweep")
    for a, b in (PATHS, PACKED):
        if meta[a]["csv_sha256"] == meta[b]["csv_sha256"]:
            raise ValueError(f"{b}: duplicate sweep")
    for name, engine in zip(SESSIONS, ENGINES, strict=True):
        run = meta[name]
        if (run["engine"] != engine or run["compiler"] != ref["compiler"]
                or run["version"] != ref["version"] or run["rounds"] != 40):
            raise ValueError(f"{name}: wrong engine, binary or edit count")


def reports(cases, paths, packs, packed_short, defaults):
    for case in cases:
        sizes = lengths(case)
        default = compare(*defaults[case.name])
        for route, metric in ROUTES.items():
            source = packs if route == "packed" else paths
            sweeps = [{n: comparison(data[case.name, n], metric) for n in sizes} for data in source]
            if route == "packed":
                tails = [comparison(packed_short[case.name, 2], metric)]
            else:
                tails = [s[2] for s in sweeps]
            verdict = decide(sizes, sweeps, tails, default["p95_ok"])
            yield case.name, route, sweeps, tails, verdict


def details(results):
    for route in ROUTES:
        if not any(label == route for _, label, *_ in results):
            continue
        print(f"\n### {route}\n")
        table(["负载", "样本", "解释器 / ORC ms", "收益 / 波动带",
               "复测解释器 / ORC ms", "复测收益 / 波动带", "较静态版收益 / 波动带，两轮"])
        for case, label, sweeps, _, _ in results:
            if route != label:
                continue
            for n in sweeps[0]:
                columns, static = [], []
                for sweep in sweeps:
                    pair = sweep[n]["interpreter"]
                    columns.extend([f"{pair['base_ns']/1e6:.3f} / {pair['orc_ns']/1e6:.3f}",
                                    f"{pair['gain']:+.2%} / {pair['band']:.2%}"])
                    if "static" in sweep[n]:
                        other = sweep[n]["static"]
                        static.append(f"{other['gain']:+.2%} / {other['band']:.2%}")
                line(case, n, *columns, "，".join(static) or "—")


def check_extension(pair, base, kind):
    keys = ("processor", "kernel", "python", "cpus", "rounds", "sources", "time_sha256")
    keys += (("compiler", "standalone", "version", "batch") if kind == "paths"
             else ("probe", "llvm", "repeats"))
    if (len(pair) != 2 or pair[0]["csv_sha256"] == pair[1]["csv_sha256"]
            or any(item.get("extended") is not True or any(item[k] != base[k] for k in keys)
                   for item in pair)):
        raise ValueError(f"wrong or duplicate extended {kind} measurements")


def extension(root, meta, results, defaults, full):
    paths, packs = [], []
    for target, key, validator in ((paths, "paths", engine_paths.validate),
                                   (packs, "packed", engine_packed.validate)):
        files = [root / f"{key}-extra{suffix}.csv" for suffix in ("", "-repeat")]
        pair = [json.loads(p.with_suffix(".json").read_text(), object_pairs_hook=unique_fields)
                for p in files]
        check_extension(pair, meta[key], key)
        target.extend(validator(path, source=original) for path in files)
    print("\n独立加测，保留原六档判定。\n")
    table(["负载", "入口", "加测长度", "原 2N 过线", "加测两轮相邻过线", "含强制短测的判定"])
    extra = []
    for case, route, main, tails, _ in results:
        if route == "cli":
            continue
        source = packs if route == "packed" else paths
        maximum = max(main[0])
        eligible = all(pair["passes"] for sweep in main for pair in sweep[maximum].values())
        # The extension has a fixed, published case inventory. On a different
        # machine the original winners may differ. Report that, don't resample.
        if (case, maximum) not in source[0]:
            continue
        sizes = (maximum, 2*maximum)
        sweeps = [{n: comparison(data[case, n], ROUTES[route]) for n in sizes} for data in source]
        verdict = decide(sizes, sweeps, tails, compare(*defaults[case])["p95_ok"])
        extra.append((case, route, sweeps, tails, verdict))
        line(case, route, f"{maximum} / {2*maximum}", "是" if eligible else "否",
             "是" if verdict["adjacent"] else "否",
             verdict["reason"] if eligible else "primary_2n_not_confirmed")
    if full:
        details(extra)
    return extra


def audit(root, full=False, baseline=None):
    def manifest(path):
        return json.loads(path.read_text(), object_pairs_hook=unique_fields)

    meta = {name: manifest(root / f"{name}.json") for name in FILES}
    previous = (digest(baseline) if baseline else
                manifest(Path("docs/measurements/stage-7d3/feedback.json"))["standalone"])
    errors = engine_errors.validate(root / "errors.json")
    verify_meta(meta, errors, previous)
    default = short.validate(root / "short.csv", source=original)
    paths = [engine_paths.validate(root / f"{name}.csv", source=original) for name in PATHS]
    packs = [engine_packed.validate(root / f"{name}.csv", source=original) for name in PACKED]
    packed_short = engine_packed.validate(root / f"{SHORT_PACKED}.csv", source=original)
    cases = workloads() + workloads("extended")
    results = list(reports(cases, paths, packs, packed_short, default))
    print("两次采集均过线的相邻长度，以及两拍 ORC 对同构建解释器的 P95 变化。\n")
    table(["负载", "入口", "相邻长度", "短测 P95 变化", "判定"])
    for name, route, _, tails, verdict in results:
        edges = ", ".join(f"{a}–{b}" for a, b in verdict["adjacent"])
        changes = " / ".join(f"{tail['interpreter']['p95_change']:+.1%}" for tail in tails)
        line(name, route, edges or "—", changes, verdict["reason"])
    if full:
        details(results)
    extension(root, meta, results, default, full)
    print("\n### 静态短测\n")
    short.summary(root / "short.csv", source=original)
    sessions = [long_session.validate(root / f"{name}.csv") for name in SESSIONS]
    for pair in zip(*sessions, strict=True):
        for k in ("step", "edit", "outcome", "samples", "fault_index", "phase", *long_session.CACHE):
            if pair[0][k] != pair[1][k]:
                raise ValueError(f"different edit histories at {k}")
    for name, rows in zip(SESSIONS, sessions, strict=True):
        print(f"\n### {name}\n")
        long_session.print_summary(rows)
    print(f"\n首错核验每个引擎 {sum(len(f['faults']) for f in errors['faults'].values())} 例，"
          f"不支持的请求与显式重试 {len(errors['rejected'])} 例。")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--full", action="store_true", help="show all lengths, gains and noise bands")
    parser.add_argument("--baseline", type=Path, help="locally rebuilt 7d.3 static executable")
    args = parser.parse_args()
    audit(args.root, args.full, args.baseline)
