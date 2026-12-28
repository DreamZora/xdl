"""Rebuild independent fixtures and recompute two-window acceptance from raw samples."""
import argparse
from pathlib import Path
from statistics import median

from ..stage72 import encode, require
from ..stage74 import encoded
from ..stage83legacy import read
from ..stage87counter import PHASES
from . import CASES, HERE, JIT, LENGTHS, LLVM, STATIC, Fixture, sha
from .__main__ import labels, schedule
from .checks import check_diag, controls, wide
from .short import schedule as short_schedule

KEYS = ("cold", *map(str, LENGTHS), "error", "repair")
LONG = str(LENGTHS[-1])


def verify_controls(data):
    require(data["build"] == read(HERE / "builds.json") and data["static"] == STATIC
            and data["llvm"] == LLVM, "program identity")
    require(set(data["checks"]) == set(data["inputs"]) == set(CASES), "suite")
    for name in CASES:
        case = Fixture(name)
        require(case.info == data["inputs"][name], "changed source or replay")
        observed = data["checks"][name]
        require(set(observed) == set(labels(name, 1)) - {"repeat"}, "missing control")
        sample = observed["base"]
        require(all(encoded(v) == encoded(sample) for v in observed.values()), "diagnostic drift")
        require(set(sample) == {entry[0] for entry in controls(case)}, "control set")
        for entry in controls(case):
            check_diag(case, entry, sample[entry[0]])
    expected = [dict(sample=i, before=r.get("before"), after=r["expect"])
                for i, r in enumerate(wide(), 1)]
    n = len(expected)
    expected.append(dict(samples=n, checked=n, engine="interpreter", status="ok"))
    signature = sha(encoded(expected))
    reject = "ORC requires a build with --features llvm-orc"
    limits = {k: dict(wide=signature, rejection=reject, retry=True) for k in ("base", "fast", "llvm")}
    limits["llvm"]["rejection"] = "ORC does not support explicit clock events"
    limits["wide_orc"] = "LLVM ORC supports values up to 128 bits, got 129 bits"
    require(data["limits"] == limits, "unsupported engine or wide conversion")


def verify_samples(data, *, short=False):
    rows = data["samples"]
    expected_order = list(short_schedule() if short else schedule())
    keys = {"cold", "2", "error", "repair"} if short else set(KEYS)
    require([(r["cpu"], r["round"], r["case"], r["label"]) for r in rows] == expected_order,
            "missing sample or changed order")
    require(set(data["loads"]) == {f"{cpu}.{i}" for cpu, i, _, _ in expected_order} and
            all(len(v) == 3 and min(v) >= 0 for v in data["loads"].values()), "load")
    for r in rows:
        timings = r["timings"]
        require(set(timings) == keys and r["peak_kib"] > 0, "incomplete measurements")
        for key, t in timings.items():
            require(all(type(t[k]) is int and t[k] >= 0 for k in ("first", "tail", "cpu", "wait"))
                    and t["wall"] == t["first"] + t["tail"] > 0
                    and (key != LONG or t["cpu"] > 0), "invalid time")
            if r["label"] in ("probe", "fast_probe"):
                expected = int(key) if key.isdigit() else (1024 if key == "error" else 2)
                require(t["rows"] == expected and set(t["phases"]) == set(PHASES)
                        and all(type(v) is int and v > 0 for v in t["phases"].values()),
                        "phase or count")
            else:
                require("phases" not in t and "rows" not in t, "unexpected probe")
            if r["label"] == "jit_probe":
                require(set(t["jit"]) == set(JIT) and t["jit"] == timings["cold"]["jit"]
                        and min(t["jit"].values()) > 0, "compilation identity")
            else:
                require("jit" not in t, "unexpected JIT instrumentation")


def ratio(a, b):
    return [100 * (y / x - 1) for x, y in zip(a, b, strict=True)]


def trial(values):
    a, b, r = (values[k] for k in ("base", "fast", "repeat"))
    change = median(ratio(a, b))
    noise = median(map(abs, ratio(a, r)))
    alternate = median(ratio(r, b))
    return dict(delta_pct=change, noise_pct=noise, alt_pct=alternate,
                faster=change < -noise and alternate < 0)


def jit_comparison(a, b):
    m = median(a)
    band = 300 * median(abs(x-m) for x in a) / m
    gain = -median(ratio(a, b))
    return dict(gain_pct=gain, band_pct=band, passed=gain > band)


def tail(values):
    baseline = max(max(values["base"]), max(values["repeat"]))
    return 100 * (max(values["fast"]) - baseline) / baseline


def distribution(values):
    # Nearest rank, e.g. rank 12 of 12 and 97 of 102.
    return dict(p50=median(values), p95=sorted(values)[(95 * len(values) - 1) // 100])


def summarize(rows):
    groups = {k: [r for r in rows if r["label"] == k] for k in labels(rows[0]["case"], 1)}

    def values(key, metric="wall"):
        return {k: [r["timings"][key][metric] for r in group] for k, group in groups.items()}

    wall = {key: values(key) for key in KEYS}
    peak = {k: [r["peak_kib"] for r in group] for k, group in groups.items()}
    result = dict(wall_ns={key: {k: distribution(v) for k, v in timing.items()}
                           for key, timing in wall.items()},
                  max_kib={k: max(v) for k, v in peak.items()},
                  paired={key: trial(timing) for key, timing in wall.items()},
                  cpu=trial(values(LONG, "cpu")), probes={})
    result["risk_pct"] = {key: tail(wall[key]) for key in ("cold", LONG, "error", "repair")}
    result["risk_pct"]["peak"] = tail(peak)
    for label in ("probe", "fast_probe"):
        phases = [r["timings"][LONG]["phases"] for r in groups[label]]
        orig = "base" if label == "probe" else "fast"
        result["probes"][label] = dict(
            phase_ns={k: median(p[k] for p in phases) for k in PHASES},
            share_pct={k: median(100*p[k]/sum(p.values()) for p in phases) for k in PHASES},
            startup_model_ns=distribution([r["timings"]["cold"]["phases"]["model"]
                                           for r in groups[label]]),
            overhead_pct=median(ratio(wall[LONG][orig], wall[LONG][label])))
    if "orc" in groups:
        parts = [r["timings"]["cold"]["jit"] for r in groups["jit_probe"]]
        result["jit_ns"] = {k: distribution([p[k] for p in parts]) for k in JIT}
        result["jit_ns"]["total"] = distribution([sum(p.values()) for p in parts])
        result["orc"] = {str(n): {k: jit_comparison(wall[str(n)][k], wall[str(n)]["orc"])
                                   for k in ("base", "llvm")} for n in LENGTHS}
        result["orc_cold_p95_pct"] = {}
        for k in ("base", "llvm"):
            timings = wall["cold"]
            change = 100 * (max(timings["orc"]) / max(timings[k]) - 1)
            threshold = max(5, jit_comparison(timings[k], timings["orc"])["band_pct"])
            result["orc_cold_p95_pct"][k] = dict(change=change, threshold=threshold,
                                                  passed=change <= threshold)
    return result


def decide(windows):
    risks = {core: [k for k, pct in w["risk_pct"].items() if pct > 5]
             for core, w in windows.items()}
    faster = all(w["paired"][LONG]["faster"] and w["cpu"]["faster"] for w in windows.values())
    result = dict(faster=faster, risks=risks, trial_pass=faster and not any(risks.values()))
    if "orc" in windows["10"]:
        passed = [all(v["passed"] for w in windows.values() for v in w["orc"][str(n)].values())
                  for n in LENGTHS]
        result["orc_adjacent"] = [list(LENGTHS[i:i+2]) for i in range(len(passed)-1)
                                  if passed[i] and passed[i+1]]
        result["orc_short_ok"] = all(v["passed"] for w in windows.values()
                                     for v in w["orc_cold_p95_pct"].values())
    return result


def audit(data):
    verify_samples(data)
    verify_controls(data)
    rows = data["samples"]
    report = dict(processes=len(rows), timed_requests=len(rows)*len(KEYS),
                  max_load=max(v[0] for v in data["loads"].values()),
                  max_long_wait_pct=max(100*r["timings"][LONG]["wait"]/r["timings"][LONG]["wall"]
                                        for r in rows), cases={})
    for name in CASES:
        windows = {str(cpu): summarize([r for r in rows if r["case"] == name and r["cpu"] == cpu])
                   for cpu in (10, 12)}
        report["cases"][name] = dict(windows=windows, decision=decide(windows))
    return report


def audit_short(data, main):
    verify_samples(data, short=True)
    ids = dict(base=STATIC, repeat=STATIC, llvm=LLVM, orc=LLVM,
               **{k: v["compiler"] for k, v in main["build"]["builds"].items()})
    require(data["tools"] == ids, "changed short programs")
    rows = data["samples"]
    summary = dict(processes=len(rows), max_load=max(v[0] for v in data["loads"].values()),
                   risks=[], cases={})
    for name in CASES:
        windows = summary["cases"][name] = {}
        for cpu in (10, 12):
            group = [r for r in rows if r["case"] == name and r["cpu"] == cpu]
            window = windows[str(cpu)] = {}
            for key in ("cold", "2", "error", "repair"):
                stats = {k: distribution([r["timings"][key]["wall"] for r in group
                                          if r["label"] == k]) for k in ("base", "fast", "repeat")}
                limit = max(stats[k]["p95"] for k in ("base", "repeat"))
                pct = 100 * (stats["fast"]["p95"] - limit) / limit
                if pct > 5:
                    summary["risks"].append([name, cpu, key])
                window[key] = dict(wall_ns=stats, change_pct=pct)
    return summary


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("samples", type=Path)
    cli.add_argument("--short", type=Path)
    args = cli.parse_args()
    raw = read(args.samples)
    result = audit(raw)
    if args.short:
        result["short"] = audit_short(read(args.short), raw)
    print(encode(result).decode(), end="")
